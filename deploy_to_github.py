#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A股选股云端工作台 · 一键全自动部署到 GitHub Actions + GitHub Pages（零手工配置版）。

本脚本在用户本机运行，直连 GitHub 官方 REST API 自动完成全部 5 步：
  1) 验证 GitHub Token，自动创建公开仓库（默认 astock-workbench）；
  2) 自动打包上传全部 60+ 个源码文件与隐藏的 .github/workflows/astock_cloud.yml（无需安装 git）；
  3) 自动创建 gh-pages 站点分支（内置自动刷新的初始化进度页）并开启 GitHub Pages 永久固定网址；
  4) 自动开启 Actions 写入权限并触发首次云端运行（自动回补近 35 个交易日历史胜率库 + 生成今日全套报表）；
  5) 自动在浏览器打开你的永久固定看板网址与云端运行实时进度页。
"""
import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
TOKEN_NEW_URL = 'https://github.com/settings/tokens/new?description=astock-workbench-auto&scopes=repo,workflow'
SKIP_DIRS = {'__pycache__', '.git', '_gh_pages', 'logs', 'archive'}
SKIP_EXTS = ('.pyc', '.pyo', '.log', '.cdn.bak')


def is_macos_gui():
    return sys.platform == 'darwin' and '--non-interactive' not in sys.argv


def mac_alert_open_token():
    script = (
        'display dialog "即将为你打开 GitHub 官方授权页（所需权限 repo 与 workflow 已自动勾选）。\n\n'
        '操作只需 2 步：\n'
        '1. 在打开的网页拉到最底部，点击绿色【Generate token】按钮；\n'
        '2. 复制生成的 ghp_ 开头的一串字符，回到本窗口粘贴。" '
        'with title "A股选股云端工作台 · 一键上云 (1/2)" '
        'buttons {"取消", "打开 GitHub 授权页"} default button "打开 GitHub 授权页"'
    )
    r = subprocess.run(['/usr/bin/osascript', '-e', script], capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(0)
    webbrowser.open(TOKEN_NEW_URL)
    time.sleep(1.0)


def mac_prompt_input(prompt_msg, title, default_val=''):
    esc_msg = prompt_msg.replace('\\', '\\\\').replace('"', '\\"')
    esc_title = title.replace('\\', '\\\\').replace('"', '\\"')
    esc_def = default_val.replace('\\', '\\\\').replace('"', '\\"')
    script = (
        f'text returned of (display dialog "{esc_msg}" '
        f'with title "{esc_title}" default answer "{esc_def}" '
        f'buttons {{"取消", "确定"}} default button "确定")'
    )
    r = subprocess.run(['/usr/bin/osascript', '-e', script], capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(0)
    return r.stdout.strip()


def mac_done_dialog(pages_url, actions_url):
    msg = (
        f'🎉 云端工作台已全自动部署完成！\n\n'
        f'永久固定看板网址：\n{pages_url}\n\n'
        f'云端后台已启动首次【35日历史数据回补 + 今日全套报表生成】，约 5～8 分钟跑完后固定网址会自动展示全套选股总表。'
    ).replace('\\', '\\\\').replace('"', '\\"')
    script = (
        f'display dialog "{msg}" with title "部署成功 · 永久链接已就绪" '
        f'buttons {{"打开固定看板与进度"}} default button "打开固定看板与进度"'
    )
    subprocess.run(['/usr/bin/osascript', '-e', script], capture_output=True, text=True)


class GitHubClient:
    def __init__(self, token, api_base='https://api.github.com'):
        self.token = token.strip()
        self.api_base = api_base.rstrip('/')

    def request(self, method, path, payload=None, allow_statuses=()):
        url = self.api_base + path
        data = json.dumps(payload, ensure_ascii=False).encode('utf-8') if payload is not None else None
        headers = {
            'Authorization': f'Bearer {self.token}',
            'Accept': 'application/vnd.github+json',
            'X-GitHub-Api-Version': '2022-11-28',
            'User-Agent': 'astock-workbench-deployer/1.0',
        }
        if data is not None:
            headers['Content-Type'] = 'application/json; charset=utf-8'
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read().decode('utf-8', 'ignore')
                body = json.loads(raw) if raw.strip() else {}
                return resp.status, body, dict(resp.headers)
        except urllib.error.HTTPError as e:
            raw = e.read().decode('utf-8', 'ignore')
            try:
                body = json.loads(raw) if raw.strip() else {}
            except Exception:
                body = {'message': raw}
            if e.code in allow_statuses:
                return e.code, body, dict(e.headers or {})
            raise RuntimeError(f'GitHub API {method} {path} 失败 (HTTP {e.code}): {body.get("message", raw)}')


def collect_project_files(root_dir):
    """收集目录下全部需上传的工程文件（自动包含隐藏的 .github/workflows/astock_cloud.yml）。"""
    items = []
    for cur_root, dirs, files in os.walk(root_dir):
        dirs[:] = [d for d in sorted(dirs) if d not in SKIP_DIRS]
        for fn in sorted(files):
            if fn == '.DS_Store' or fn.endswith(SKIP_EXTS):
                continue
            full_p = os.path.join(cur_root, fn)
            rel_p = os.path.relpath(full_p, root_dir).replace(os.sep, '/')
            mode = '100755' if fn.endswith(('.sh', '.command')) else '100644'
            items.append((rel_p, full_p, mode))
    return items


def build_waiting_index_html(owner, repo):
    actions_url = f'https://github.com/{owner}/{repo}/actions'
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="25">
<title>A股选股云端工作台 · 首次初始化中</title>
<style>
body{{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;background:#f3f6fb;color:#1e293b;display:flex;align-items:center;justify-content:center;min-height:90vh;margin:0;padding:20px}}
.box{{max-width:620px;background:#fff;border-radius:16px;padding:34px 36px;box-shadow:0 10px 30px rgba(15,23,42,.08);text-align:center;border:1px solid #e2e8f0}}
.spin{{width:42px;height:42px;border:4px solid #dbeafe;border-top-color:#2563eb;border-radius:50%;animation:sp 1s linear infinite;margin:0 auto 18px}}
@keyframes sp{{to{{transform:rotate(360deg)}}}}
h1{{font-size:21px;margin:0 0 12px;color:#0f172a}}
p{{font-size:14px;color:#475569;line-height:1.8;margin:0 0 18px}}
.btn{{display:inline-block;text-decoration:none;background:#1d4ed8;color:#fff;padding:10px 20px;border-radius:10px;font-size:14px;font-weight:600}}
.sub{{font-size:12px;color:#94a3b8;margin-top:16px}}
</style></head><body><div class="box">
<div class="spin"></div>
<h1>✅ 云端工作台部署成功，正在生成首批报表...</h1>
<p>GitHub 云端服务器正在执行首次<b>「近 35 个交易日历史选票回补 + 今日全套 17 份 HTML/Excel 报表构建」</b>，预计耗时 <b>5～8 分钟</b>。<br>本网址即为你的<b>永久固定看板链接</b>（可直接收藏），页面每 25 秒自动刷新，跑完后将自动切换为完整选股总导航！</p>
<a class="btn" href="{actions_url}" target="_blank">查看 GitHub 云端实时运行进度 →</a>
<div class="sub">仓库：{owner}/{repo} · 每日按北京时间 09:26 / 11:32 / 14:30 / 15:05 / 20:40 自动更新</div>
</div></body></html>"""


def main():
    api_base = 'https://api.github.com'
    token = os.environ.get('GITHUB_TOKEN_DEPLOY', '').strip()
    repo_name = 'astock-workbench'

    for a in sys.argv[1:]:
        if a.startswith('--api-base='):
            api_base = a.split('=', 1)[1].strip()
        elif a.startswith('--token='):
            token = a.split('=', 1)[1].strip()
        elif a.startswith('--repo='):
            repo_name = a.split('=', 1)[1].strip()

    print('==========================================================')
    print('  A股技术形态选股工作台 · 一键全自动部署到 GitHub 云端')
    print('==========================================================')

    if not token:
        if is_macos_gui():
            mac_alert_open_token()
            token = mac_prompt_input(
                '请按 Command+V 粘贴刚才复制的 GitHub Token（ghp_...）：\n\n（仅在本机直连 GitHub 官方接口部署，不会写入任何文件）',
                'A股选股云端工作台 · 一键上云 (2/2)'
            )
            repo_in = mac_prompt_input(
                '请确认云端仓库名称（直接点【确定】使用默认名称即可）：',
                '确认仓库名称',
                default_val=repo_name
            )
            if repo_in:
                repo_name = repo_in.strip()
        else:
            print('\n第 1 步：正在为你打开 GitHub Token 授权页（权限 repo、workflow 已自动勾选）...')
            print('若浏览器未自动弹出，请复制打开：\n  ' + TOKEN_NEW_URL)
            try:
                webbrowser.open(TOKEN_NEW_URL)
            except Exception:
                pass
            token = input('\n请在网页底部点击绿色【Generate token】，复制后粘贴到这里并按回车: ').strip()
            r_in = input(f'请输入要创建的仓库名 [直接回车默认 {repo_name}]: ').strip()
            if r_in:
                repo_name = r_in

    if not token:
        raise SystemExit('❌ 未输入 GitHub Token，已取消。')

    gh = GitHubClient(token, api_base=api_base)

    # 1. 校验用户与权限
    print('\n[1/5] 正在验证 GitHub 账号与授权范围...', flush=True)
    _, user_info, hdrs = gh.request('GET', '/user')
    owner = user_info['login']
    scopes_raw = hdrs.get('X-OAuth-Scopes') or hdrs.get('x-oauth-scopes') or ''
    if scopes_raw:
        scopes = {s.strip() for s in scopes_raw.split(',') if s.strip()}
        if 'workflow' not in scopes or 'repo' not in scopes:
            raise SystemExit(
                f'❌ 当前 Token 权限不足（检测到: {scopes_raw}）。\n'
                f'请重新打开 {TOKEN_NEW_URL} 确保同时勾选【repo】和【workflow】两项！'
            )
    print(f'  ✅ 账号验证通过: {owner}')

    # 2. 检查或创建公开仓库
    print(f'[2/5] 正在准备公开仓库 {owner}/{repo_name}...', flush=True)
    st, repo_info, _ = gh.request('GET', f'/repos/{owner}/{repo_name}', allow_statuses=(404,))
    if st == 404:
        _, repo_info, _ = gh.request('POST', '/user/repos', {
            'name': repo_name,
            'description': 'A股技术形态选股与滚动回测云端工作台',
            'private': False,
            'auto_init': True,
        })
        print(f'  ✅ 已自动新建公开仓库: https://github.com/{owner}/{repo_name}')
        time.sleep(0.5 if '--non-interactive' in sys.argv else 1.5)
    else:
        print(f'  ✅ 检测到已有仓库: https://github.com/{owner}/{repo_name}，将直接同步更新')

    default_branch = repo_info.get('default_branch') or 'main'

    base_sha = None
    base_tree_sha = None
    for attempt in range(6):
        st_b, br_info, _ = gh.request('GET', f'/repos/{owner}/{repo_name}/branches/{default_branch}',
                                      allow_statuses=(404, 409))
        if st_b == 200 and br_info.get('commit', {}).get('sha'):
            base_sha = br_info['commit']['sha']
            base_tree_sha = ((br_info['commit'].get('commit') or {}).get('tree') or {}).get('sha')
            break
        if attempt == 1:
            gh.request('PUT', f'/repos/{owner}/{repo_name}/contents/README.md', {
                'message': 'chore: init repository',
                'content': base64.b64encode(b'# A-Share Screener Workbench\n').decode('ascii'),
            }, allow_statuses=(409, 422))
        time.sleep(0.3 if '--non-interactive' in sys.argv else 1.5)
    if not base_sha:
        raise SystemExit('❌ 无法获取仓库默认分支基准提交，请重试。')

    # 3. 批量并发上传全部文件（若本地 my_holdings.json 非空则直接同步上传；若本地为空模板则保护云端已有持仓不覆盖）
    files = collect_project_files(HERE)
    loc_mh = os.path.join(HERE, 'my_holdings.json')
    if os.path.exists(loc_mh):
        try:
            loc_list = json.load(open(loc_mh, encoding='utf-8')).get('holdings') or []
            if not loc_list:
                st_mh, _, _ = gh.request('GET', f'/repos/{owner}/{repo_name}/contents/my_holdings.json', allow_statuses=(404,))
                if st_mh == 200:
                    files = [it for it in files if it[0] != 'my_holdings.json']
                    print('  🛡️ 检测到云端已有 my_holdings.json，已自动跳过本地空模板覆盖')
        except Exception:
            pass
    print(f'[3/5] 正在上传全部 {len(files)} 个工程文件（含隐藏定时配置 .github/workflows）...', flush=True)

    def upload_blob(item):
        rel_p, full_p, mode = item
        raw_bytes = open(full_p, 'rb').read()
        b64 = base64.b64encode(raw_bytes).decode('ascii')
        _, b_res, _ = gh.request('POST', f'/repos/{owner}/{repo_name}/git/blobs', {
            'content': b64,
            'encoding': 'base64',
        })
        return {'path': rel_p, 'mode': mode, 'type': 'blob', 'sha': b_res['sha']}

    tree_entries = []
    done_n = 0
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = [ex.submit(upload_blob, it) for it in files]
        for fu in as_completed(futs):
            tree_entries.append(fu.result())
            done_n += 1
            if done_n % 15 == 0 or done_n == len(files):
                print(f'  上传进度: {done_n}/{len(files)}', flush=True)

    tree_entries.sort(key=lambda x: x['path'])
    tree_payload = {'tree': tree_entries}
    if base_tree_sha:
        tree_payload['base_tree'] = base_tree_sha
    _, tree_res, _ = gh.request('POST', f'/repos/{owner}/{repo_name}/git/trees', tree_payload)
    _, commit_res, _ = gh.request('POST', f'/repos/{owner}/{repo_name}/git/commits', {
        'message': 'feat: one-click deploy A-share cloud screener workbench',
        'tree': tree_res['sha'],
        'parents': [base_sha],
    })
    gh.request('PATCH', f'/repos/{owner}/{repo_name}/git/refs/heads/{default_branch}', {
        'sha': commit_res['sha'],
        'force': True,
    })
    print(f'  ✅ 主分支 {default_branch} 代码与定时工作流已同步完成！')

    # 4. 初始化 gh-pages 分支并自动开启 GitHub Pages 永久链接
    print('[4/5] 正在自动开启 GitHub Pages 永久固定看板链接...', flush=True)
    st_gp, _, _ = gh.request('GET', f'/repos/{owner}/{repo_name}/branches/gh-pages', allow_statuses=(404,))
    if st_gp == 404:
        wait_html = build_waiting_index_html(owner, repo_name).encode('utf-8')
        _, b_idx, _ = gh.request('POST', f'/repos/{owner}/{repo_name}/git/blobs', {
            'content': base64.b64encode(wait_html).decode('ascii'), 'encoding': 'base64',
        })
        _, b_nj, _ = gh.request('POST', f'/repos/{owner}/{repo_name}/git/blobs', {
            'content': '', 'encoding': 'utf-8',
        })
        _, gp_tree, _ = gh.request('POST', f'/repos/{owner}/{repo_name}/git/trees', {
            'tree': [
                {'path': 'index.html', 'mode': '100644', 'type': 'blob', 'sha': b_idx['sha']},
                {'path': '.nojekyll', 'mode': '100644', 'type': 'blob', 'sha': b_nj['sha']},
            ]
        })
        _, gp_commit, _ = gh.request('POST', f'/repos/{owner}/{repo_name}/git/commits', {
            'message': 'chore(pages): init gh-pages waiting portal',
            'tree': gp_tree['sha'],
            'parents': [],
        })
        gh.request('POST', f'/repos/{owner}/{repo_name}/git/refs', {
            'ref': 'refs/heads/gh-pages',
            'sha': gp_commit['sha'],
        }, allow_statuses=(422,))

    st_pg, pg_info, _ = gh.request('GET', f'/repos/{owner}/{repo_name}/pages', allow_statuses=(404,))
    if st_pg == 404:
        st_cr, pg_info, _ = gh.request('POST', f'/repos/{owner}/{repo_name}/pages', {
            'source': {'branch': 'gh-pages', 'path': '/'}
        }, allow_statuses=(409, 422))
        if st_cr == 422:
            print('  ⚠️ 提示: 当前仓库为私有且免费账号不支持私有 Pages，请将仓库设为 Public 或在 Actions 摘要查看。')
    else:
        gh.request('PUT', f'/repos/{owner}/{repo_name}/pages', {
            'source': {'branch': 'gh-pages', 'path': '/'}
        }, allow_statuses=(400, 409, 422))

    pages_url = (pg_info.get('html_url') if isinstance(pg_info, dict) else None) or f'https://{owner.lower()}.github.io/{repo_name}/'
    print(f'  ✅ 永久固定看板网址已启用: {pages_url}')

    # 5. 开启 Actions 读写权限并自动触发首次 35 日历史回补任务
    print('[5/5] 正在触发云端首次运行（自动回补近 35 日历史胜率底座 + 生成今日全套报表）...', flush=True)
    gh.request('PUT', f'/repos/{owner}/{repo_name}/actions/permissions', {
        'enabled': True, 'allowed_actions': 'all'
    }, allow_statuses=(403, 404, 422))
    gh.request('PUT', f'/repos/{owner}/{repo_name}/actions/permissions/workflow', {
        'default_workflow_permissions': 'write'
    }, allow_statuses=(403, 404, 422))

    dispatched = False
    for _ in range(10):
        time.sleep(0.2 if '--non-interactive' in sys.argv else 2.5)
        st_d, _, _ = gh.request(
            'POST',
            f'/repos/{owner}/{repo_name}/actions/workflows/astock_cloud.yml/dispatches',
            {'ref': default_branch, 'inputs': {'mode': 'auto'}},
            allow_statuses=(404, 422)
        )
        if st_d in (200, 201, 204):
            dispatched = True
            break
    actions_url = f'https://github.com/{owner}/{repo_name}/actions'
    if dispatched:
        print(f'  ✅ 已成功启动云端首次任务！实时进度: {actions_url}')
    else:
        print(f'  ⚠️ 工作流索引稍有延迟，请在打开的页面点一次 Run workflow: {actions_url}')

    print('\n==========================================================')
    print('  🎉 全部搞定！以后电脑关机也会每天在云端自动跑数更新！')
    print(f'  👉 你的永久固定查看网址（请收藏）: {pages_url}')
    print(f'  👉 云端后台实时运行进度页        : {actions_url}')
    print('==========================================================\n')

    if '--non-interactive' not in sys.argv:
        try:
            webbrowser.open(actions_url)
            webbrowser.open(pages_url)
        except Exception:
            pass
        if is_macos_gui():
            mac_done_dialog(pages_url, actions_url)


if __name__ == '__main__':
    main()
