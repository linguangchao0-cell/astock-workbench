// -*- coding: utf-8 -*-
// macOS 免 Python 原生一键上云脚本（基于系统自带 osascript JXA + curl，无需安装 Xcode 工具）
ObjC.import('Foundation');
ObjC.import('stdlib');

var app = Application.currentApplication();
app.includeStandardAdditions = true;

function run(argv) {
    var fm = $.NSFileManager.defaultManager;
    var rootDir = argv.length > 0 ? argv[0] : ObjC.unwrap(fm.currentDirectoryPath);
    var tokenUrl = "https://github.com/settings/tokens/new?description=astock-workbench-auto&scopes=repo,workflow";

    try {
        app.displayDialog(
            "即将为你打开 GitHub 官方授权页（所需权限 repo 与 workflow 已自动勾选）。\n\n" +
            "操作只需 2 步：\n" +
            "1. 在打开的网页拉到最底部，点击绿色【Generate token】按钮；\n" +
            "2. 复制生成的 ghp_ 开头的一串字符，回到弹窗粘贴。",
            { withTitle: "A股选股云端工作台 · 一键上云 (1/2)", buttons: ["取消", "打开 GitHub 授权页"], defaultButton: "打开 GitHub 授权页" }
        );
    } catch (e) {
        return "已取消";
    }

    app.doShellScript('open "' + tokenUrl + '"');
    delay(1.0);

    var token = "";
    try {
        var r1 = app.displayDialog(
            "请按 Command+V 粘贴刚才复制的 GitHub Token（ghp_...）：\n\n（仅在本机直连 GitHub 官方接口部署，不会保存或外传）",
            { withTitle: "A股选股云端工作台 · 一键上云 (2/2)", defaultAnswer: "", buttons: ["取消", "确定"], defaultButton: "确定" }
        );
        token = r1.textReturned.trim();
    } catch (e) {
        return "已取消";
    }
    if (!token) {
        app.displayAlert("未输入 GitHub Token，部署已取消。");
        return;
    }

    var repoName = "astock-workbench";
    try {
        var r2 = app.displayDialog(
            "请确认云端仓库名称（直接点【开始自动部署】即可）：",
            { withTitle: "确认仓库名称", defaultAnswer: repoName, buttons: ["取消", "开始自动部署"], defaultButton: "开始自动部署" }
        );
        if (r2.textReturned.trim()) repoName = r2.textReturned.trim();
    } catch (e) {
        return "已取消";
    }

    var tmpPayload = "/tmp/astock_gh_payload_" + $.getpid() + ".json";
    var tmpResp = "/tmp/astock_gh_resp_" + $.getpid() + ".json";

    function ghReq(method, path, bodyObj) {
        var cmd = '/usr/bin/curl -sS -o "' + tmpResp + '" -w "%{http_code}" -X ' + method +
                  ' -H "Authorization: Bearer ' + token + '"' +
                  ' -H "Accept: application/vnd.github+json"' +
                  ' -H "X-GitHub-Api-Version: 2022-11-28"' +
                  ' -H "User-Agent: astock-mac-deployer"';
        if (bodyObj !== null && bodyObj !== undefined) {
            var jsonStr = JSON.stringify(bodyObj);
            $(jsonStr).writeToFileAtomicallyEncodingError(tmpPayload, true, $.NSUTF8StringEncoding, null);
            cmd += ' -H "Content-Type: application/json; charset=utf-8" --data-binary @"' + tmpPayload + '"';
        }
        cmd += ' "https://api.github.com' + path + '"';
        var codeStr = app.doShellScript(cmd).trim();
        var status = parseInt(codeStr, 10) || 0;
        var raw = ObjC.unwrap($.NSString.stringWithContentsOfFileEncodingError(tmpResp, $.NSUTF8StringEncoding, null)) || "";
        var parsed = {};
        try { if (raw.trim()) parsed = JSON.parse(raw); } catch (e) { parsed = { message: raw }; }
        return { status: status, body: parsed };
    }

    function cleanup() {
        fm.removeItemAtPathError(tmpPayload, null);
        fm.removeItemAtPathError(tmpResp, null);
    }

    try {
        console.log("[1/5] 验证 GitHub 账号...");
        var u = ghReq("GET", "/user", null);
        if (u.status !== 200 || !u.body.login) {
            throw new Error("Token 验证失败 (HTTP " + u.status + "): " + (u.body.message || "请检查 Token 是否完整复制"));
        }
        var owner = u.body.login;
        console.log("  账号验证通过: " + owner);

        console.log("[2/5] 准备公开仓库 " + owner + "/" + repoName + "...");
        var rp = ghReq("GET", "/repos/" + owner + "/" + repoName, null);
        if (rp.status === 404) {
            rp = ghReq("POST", "/user/repos", {
                name: repoName,
                description: "A股技术形态选股与滚动回测云端工作台",
                private: false,
                auto_init: true
            });
            if (rp.status >= 300) throw new Error("创建仓库失败: " + (rp.body.message || rp.status));
            delay(1.8);
        }
        var defaultBranch = rp.body.default_branch || "main";

        var baseSha = "";
        var baseTreeSha = "";
        for (var k = 0; k < 6; k++) {
            var br = ghReq("GET", "/repos/" + owner + "/" + repoName + "/branches/" + defaultBranch, null);
            if (br.status === 200 && br.body.commit && br.body.commit.sha) {
                baseSha = br.body.commit.sha;
                if (br.body.commit.commit && br.body.commit.commit.tree && br.body.commit.commit.tree.sha) {
                    baseTreeSha = br.body.commit.commit.tree.sha;
                }
                break;
            }
            if (k === 1) {
                var initB64 = ObjC.unwrap($("init\n").dataUsingEncoding($.NSUTF8StringEncoding).base64EncodedStringWithOptions(0));
                ghReq("PUT", "/repos/" + owner + "/" + repoName + "/contents/README.md", {
                    message: "chore: init", content: initB64
                });
            }
            delay(1.5);
        }
        if (!baseSha) throw new Error("无法获取仓库分支基准提交");

        // 递归收集文件（含 .github）
        var skipDirs = { "__pycache__": 1, ".git": 1, "_gh_pages": 1, "logs": 1, "archive": 1 };
        var files = [];
        function walk(dir, relPrefix) {
            var arr = ObjC.unwrap(fm.contentsOfDirectoryAtPathError(dir, null)) || [];
            for (var i = 0; i < arr.length; i++) {
                var name = ObjC.unwrap(arr[i]);
                if (name === ".DS_Store" || name.endsWith(".pyc") || name.endsWith(".log") || name.endsWith(".cdn.bak")) continue;
                var full = dir + "/" + name;
                var rel = relPrefix ? (relPrefix + "/" + name) : name;
                var isDir = Ref();
                fm.fileExistsAtPathIsDirectory(full, isDir);
                if (isDir[0]) {
                    if (!skipDirs[name]) walk(full, rel);
                } else {
                    var mode = (name.endsWith(".sh") || name.endsWith(".command")) ? "100755" : "100644";
                    files.push({ rel: rel, full: full, mode: mode });
                }
            }
        }
        walk(rootDir, "");
        console.log("[3/5] 正在上传 " + files.length + " 个工程文件（含 .github/workflows）...");

        var treeEntries = [];
        for (var fIdx = 0; fIdx < files.length; fIdx++) {
            var item = files[fIdx];
            var nsData = $.NSData.dataWithContentsOfFile(item.full);
            var b64 = ObjC.unwrap(nsData.base64EncodedStringWithOptions(0));
            var bl = ghReq("POST", "/repos/" + owner + "/" + repoName + "/git/blobs", { content: b64, encoding: "base64" });
            if (bl.status >= 300) throw new Error("上传文件失败 (" + item.rel + "): " + (bl.body.message || bl.status) + "（请确认 Token 已勾选 workflow 权限）");
            treeEntries.push({ path: item.rel, mode: item.mode, type: "blob", sha: bl.body.sha });
            if ((fIdx + 1) % 15 === 0 || fIdx + 1 === files.length) {
                console.log("  进度: " + (fIdx + 1) + "/" + files.length);
            }
        }

        var trPayload = { tree: treeEntries };
        if (baseTreeSha) trPayload.base_tree = baseTreeSha;
        var tr = ghReq("POST", "/repos/" + owner + "/" + repoName + "/git/trees", trPayload);
        var cm = ghReq("POST", "/repos/" + owner + "/" + repoName + "/git/commits", {
            message: "feat: one-click deploy A-share cloud screener workbench",
            tree: tr.body.sha,
            parents: [baseSha]
        });
        ghReq("PATCH", "/repos/" + owner + "/" + repoName + "/git/refs/heads/" + defaultBranch, {
            sha: cm.body.sha, force: true
        });

        console.log("[4/5] 正在自动开启 GitHub Pages 永久链接...");
        var gpCheck = ghReq("GET", "/repos/" + owner + "/" + repoName + "/branches/gh-pages", null);
        if (gpCheck.status === 404) {
            var waitHtml = '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><meta http-equiv="refresh" content="25"><title>首次初始化中</title></head><body style="font-family:sans-serif;text-align:center;padding:60px"><h2>✅ 云端工作台部署成功，正在生成首批报表（约5-8分钟）...</h2><p>本页面每 25 秒自动刷新，完成后将自动切换为完整选股总导航。</p><p><a href="https://github.com/' + owner + '/' + repoName + '/actions">查看云端实时运行进度 →</a></p></body></html>';
            var wB64 = ObjC.unwrap($(waitHtml).dataUsingEncoding($.NSUTF8StringEncoding).base64EncodedStringWithOptions(0));
            var b1 = ghReq("POST", "/repos/" + owner + "/" + repoName + "/git/blobs", { content: wB64, encoding: "base64" });
            var b2 = ghReq("POST", "/repos/" + owner + "/" + repoName + "/git/blobs", { content: "", encoding: "utf-8" });
            var gTr = ghReq("POST", "/repos/" + owner + "/" + repoName + "/git/trees", {
                tree: [
                    { path: "index.html", mode: "100644", type: "blob", sha: b1.body.sha },
                    { path: ".nojekyll", mode: "100644", type: "blob", sha: b2.body.sha }
                ]
            });
            var gCm = ghReq("POST", "/repos/" + owner + "/" + repoName + "/git/commits", {
                message: "chore(pages): init waiting page", tree: gTr.body.sha, parents: []
            });
            ghReq("POST", "/repos/" + owner + "/" + repoName + "/git/refs", {
                ref: "refs/heads/gh-pages", sha: gCm.body.sha
            });
        }
        var pg = ghReq("GET", "/repos/" + owner + "/" + repoName + "/pages", null);
        if (pg.status === 404) {
            pg = ghReq("POST", "/repos/" + owner + "/" + repoName + "/pages", { source: { branch: "gh-pages", path: "/" } });
        }

        console.log("[5/5] 正在触发首次 35 日历史回补云端任务...");
        ghReq("PUT", "/repos/" + owner + "/" + repoName + "/actions/permissions/workflow", { default_workflow_permissions: "write" });
        for (var w = 0; w < 10; w++) {
            delay(2.5);
            var dp = ghReq("POST", "/repos/" + owner + "/" + repoName + "/actions/workflows/astock_cloud.yml/dispatches", {
                ref: defaultBranch, inputs: { mode: "auto" }
            });
            if (dp.status >= 200 && dp.status < 300) break;
        }

        var pagesUrl = "https://" + owner.toLowerCase() + ".github.io/" + repoName + "/";
        var actionsUrl = "https://github.com/" + owner + "/" + repoName + "/actions";
        cleanup();

        app.doShellScript('open "' + actionsUrl + '" && open "' + pagesUrl + '"');
        app.displayDialog(
            "🎉 云端工作台已全自动部署完成！\n\n永久固定看板网址：\n" + pagesUrl +
            "\n\n云端后台已启动首次【35日历史数据回补 + 今日全套报表生成】，约 5～8 分钟跑完后固定网址会自动展示全套选股总表。",
            { withTitle: "部署成功 · 永久链接已就绪", buttons: ["好"], defaultButton: "好" }
        );
    } catch (err) {
        cleanup();
        app.displayAlert("部署过程中遇到问题", { message: String(err.message || err) });
    }
}
