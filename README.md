# recall

> 几秒钟内搜索并恢复任何过去的 Claude Code 会话。

Claude Code 自带的 `/resume` 难用，几十几百个会话堆在项目目录下，没办法按"我当时说过什么"去找。**recall** 把 `~/.claude/projects/` 下面所有 `.jsonl` 日志全部索引到 SQLite，然后给你**三个入口**找到并跳回任意一次会话。

```text
$ recall postgres index
== 搜「postgres + index」：3 个匹配会话 ==
[ 1] 2026-04-02  myapp           ( 47条)  数据库慢查询排查，需要给 orders 表加索引...
     ↳ …这个 query 全表扫描，应该在 (user_id, created_at) 上建一个复合 index…
[ 2] 2026-04-05  data-pipeline   ( 18条)  Postgres 14 升 16 之后某些 query 变慢了...
     ↳ …pg_stat_statements 显示这条 SELECT 没走 index，需要 ANALYZE 一下…
[ 3] 2026-04-08  myapp           (123条)  迁移 mysql → postgres，索引策略...
     ↳ …mysql 的 covering index 在 postgres 里行为不一样，要改成 INCLUDE…

选择 [1-3] 或 q 退出: 1
→ 2026-04-02  9464b5c0-ddc0-4137-921e-f993c489a72b
   cwd: /Users/you/Code/myapp
[当前终端立刻进入会话，接着聊]
```

---

## 它解决什么问题

如果你重度使用 Claude Code，你大概率有过这些时刻：

- 上次和 Claude 聊到一半被打断了，第二天想接着聊，但 `/resume` 列出几十个 UUID 不知道哪个是要找的
- 想起来"上周 Claude 帮我调一个 React 报错"，但忘了在哪个项目下、哪一天，找不到了
- 同时开几个项目，每个项目下都有 N 个会话，记忆里只剩一句话的关键词
- 想看看历史上自己问过 Claude 哪些蠢问题（或者哪些好问题）

**recall 把所有会话变成可以全文搜索的数据库**——不分项目、不分时间、不分活跃归档，一个命令就能找到。找到之后还能：

- **直接在终端继续聊**（resume 到原来那个会话，cwd 也自动切回原项目）
- **在浏览器里完整看一遍内容**（user / assistant 区分样式，跟 ChatGPT 网页类似）
- **从浏览器一键打开新终端**进入会话

---

## 三个入口

| 你想要的 | 用哪个 | 速度 |
|---|---|---|
| 最快进入某个会话继续聊 | **CLI** — `recall 关键词` 选个数字 | < 1 秒 |
| 看完整对话内容、像浏览历史聊天那样 | **浏览器** — `http://127.0.0.1:7878/` | 1-2 秒 |
| 已经在 Claude Code 里，想跳到另一个老会话 | **Skill** — `/recall 关键词` | AI 自己读结果，2-3 秒 |

三个入口共享同一个数据库。装一次，三个都有。

---

## 一键安装

```bash
# 切到你想存源码的地方
git clone https://github.com/PhoenixBian/recall.git
cd recall
./install.sh
```

安装脚本会自动做下面这些事：

1. **复制源码**到 `~/.recall/`（数据目录，按用户隔离）
2. **首次扫描**所有 Claude Code 会话，建立 SQLite 数据库（1000 个会话约 15 秒）
3. **注册 launchd 任务**，每 10 分钟自动增量索引（你不需要管）
4. **启动本地 web 服务器**，监听 `127.0.0.1:7878`，开机自启
5. **写入 shell 函数**到 `~/.zshrc`（或 `~/.bashrc`），让你能直接 `recall` 命令
6. **安装 Claude Code skill** 到 `~/.claude/skills/recall/`，让 `/recall` 触发器生效

装完之后开一个新终端：

```bash
recall                  # 列最近 20 个会话
recall 关键词            # 全文搜索
recall 关键词1 关键词2    # 多关键词 AND
recall -n 50 关键词      # 自定义返回数量
recall -p Claude         # 限定项目
recall --list-projects   # 列所有项目
recall --reindex         # 立刻强制重建索引（不等 10 分钟）
recall --web             # 打开浏览器 GUI
```

或者直接打开浏览器访问 **http://127.0.0.1:7878/**。

---

## 安装选项

```bash
./install.sh                  # 默认安装所有组件
./install.sh --no-launchd     # 不注册 launchd（不要自动后台索引）
./install.sh --no-web         # 不自动启动 web 服务器
./install.sh --no-skill       # 不安装 Claude Code skill
./install.sh --no-shell       # 不动 ~/.zshrc
./install.sh --uninstall      # 完全卸载（数据目录会保留，需手动删）

# 自定义安装位置
RECALL_HOME=/custom/path ./install.sh

# 自定义 web 端口
RECALL_PORT=9999 ./install.sh
```

---

## 它是怎么工作的

Claude Code 会把每次会话的完整记录写到 `~/.claude/projects/<编码后的项目路径>/<session_id>.jsonl`。每次启动 Claude Code 都会新建一个 jsonl 文件。

```
~/.claude/projects/
├── -Users-foo-Desktop-myproject/
│   ├── abc-123.jsonl              ← 活跃会话
│   ├── def-456.jsonl
│   └── archived-sessions/         ← 7 天前的会话被自动归档到这里
│       └── ghi-789.jsonl
├── -Users-foo-Documents-anotherapp/
│   └── ...
└── ...
```

recall 做的事：

1. **扫描** `~/.claude/projects/` 下所有项目目录
2. **解析** 每个 `.jsonl` 文件，提取 user / assistant 的纯文本（跳过工具调用、tool result、thinking 块）
3. **保存原始 cwd** 到数据库（从 jsonl 的 `cwd` 字段读出）—— 这样 resume 时能 `cd` 回原项目目录
4. **写入 SQLite**，包含 sessions 表（每个会话一行）+ messages 表（每条消息一行）+ FTS5 全文索引
5. **增量更新**：state file 记录每个 jsonl 的 mtime，只重新解析改动过的文件

数据库位于 `~/.recall/recall.db`。schema 简单透明：

```sql
CREATE TABLE sessions (
    session_id      TEXT PRIMARY KEY,
    project         TEXT NOT NULL,        -- 编码后的项目目录名
    cwd             TEXT,                 -- 原始工作目录（resume 用）
    date            TEXT NOT NULL,
    last_ts         TEXT,
    git_branch      TEXT,
    model           TEXT,
    first_user_text TEXT,
    msg_count       INTEGER NOT NULL,
    is_archived     INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE messages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  TEXT NOT NULL,
    role        TEXT NOT NULL,            -- 'user' or 'assistant'
    content     TEXT NOT NULL,
    timestamp   TEXT
);

CREATE VIRTUAL TABLE messages_fts USING fts5(content, ...);
```

你可以用任何 SQLite 客户端（比如 [TablePlus](https://tableplus.com/)、`sqlite3` CLI）直接查这个库。

---

## Web 界面

`http://127.0.0.1:7878/` 提供一个完整的本地 web GUI：

**列表页**

- 顶部搜索框：输入关键词实时筛选（多关键词空格分隔，AND 关系）
- 项目下拉：限定某个项目
- 滚动到底自动加载更多（每页 30 条），1000+ 会话全部能翻到
- 每条显示：日期、项目、消息数、第一句用户消息预览、命中片段（高亮关键词）

**详情页**（点击列表里任意一条进入）

- 顶部 sticky header：返回按钮 + 元数据（项目、cwd、git 分支、消息数）+ **"在终端打开"按钮**
- 主区：完整的对话流，user 用蓝色背景，assistant 用灰色背景，按时间顺序展示
- 自适应深色 / 浅色（跟随系统）

**"在终端打开"按钮的工作原理**

浏览器无法直接执行 shell 命令——这是物理限制。所以点按钮的时候后端会通过 `osascript` 调起一个新的 Terminal.app 窗口，自动 `cd` 到原 cwd 然后跑 `claude --resume <session_id>`，新窗口被推到前台。**用户感知就是"点了一下，进会话了"**，本质是浏览器触发后端 spawn 新终端。

第一次点击的时候 macOS 可能会弹出权限请求"允许 osascript 控制 Terminal"，同意一次就行。

> 目前 spawn-on-resume 只支持 macOS。Linux 用户请使用 CLI 入口。

---

## Claude Code Skill

如果你正在 Claude Code 里聊天，突然想起"我之前聊过这个"，可以直接说：

```text
/recall postgres index
```

或者更口语：

- "翻一下我们之前关于 React hydration 的对话"
- "找一下上周那个调 OAuth 的会话"
- "我之前问过你 React hooks 的问题，那次聊到哪了"

Claude Code 会读 `~/.claude/skills/recall/SKILL.md` 里的说明，自动用 Bash 工具调 recall CLI 拿到 JSON 结果，列给你看，等你说选哪个，再用 `claude --resume` 跳过去。

这个入口的价值是：**当你没意识到自己想搜的时候，AI 帮你想起你已经聊过这件事**。

---

## 命令行完整用法

```bash
# 列表
recall                          # 最近 20 个
recall -n 50                    # 最近 50 个
recall -p Claude                # 只看 Claude 项目
recall --list-projects          # 列所有项目和会话计数

# 搜索
recall 关键词                    # 单关键词 LIKE 搜索
recall 关键词1 关键词2            # 多关键词 AND
recall -p Claude 关键词          # 限定项目搜索
recall -n 100 关键词             # 多返回结果

# 操作
recall --web                    # 启动浏览器 GUI（如果 launchd 没起的话）
recall --reindex                # 强制立刻重建索引
```

CLI 内部的交互流程：

1. 列出匹配结果（每条带编号、日期、项目、消息数、第一句话预览、命中片段）
2. 提示"选择 [1-N] 或 q 退出"
3. 输入数字 → 自动 `cd` 到原 cwd → `claude --resume <id>`，当前终端立刻接管

---

## 与同类工具对比

- **[sugarforever/sessionly](https://github.com/sugarforever/sessionly)** — Electron 桌面应用，富展示型浏览器，可以详细看每次会话的工具调用、thinking blocks、代码高亮。**用 sessionly** 如果你想*详细阅读*老会话；**用 recall** 如果你想*快速找到并继续*。两者互补不冲突。

- **Claude Code 自带 `/resume`** — 列出当前项目的会话 UUID 列表，没有搜索，没有跨项目。recall 是它的超集。

---

## 文件布局

安装后：

```
~/.recall/                              用户数据目录
├── bin/
│   ├── indexer.py                      索引器
│   └── recall.py                       CLI 主程序
├── web/
│   ├── server.py                       本地 HTTP 服务器
│   ├── index.html                      前端 SPA
│   ├── app.js
│   └── style.css
├── launchd/                            plist 模板（备份）
├── logs/                               indexer.log, web.log
├── recall.db                           SQLite 数据库（你的会话索引）
├── indexer_state.json                  增量更新状态
└── config.json                         路径与端口配置

~/Library/LaunchAgents/                 macOS 系统服务
├── com.recall.indexer.plist            每 600 秒重建索引
└── com.recall.web.plist                web 服务器（崩溃自动重启）

~/.claude/skills/recall/
└── SKILL.md                            Claude Code skill 触发器
```

---

## 隐私

**所有数据都只存在你本地。** 没有任何网络请求会发生在 recall 内部——数据库是本地 SQLite，web server 只监听 `127.0.0.1`，索引器只读 `~/.claude/projects/`。

唯一的网络请求来自你点击"在终端打开"之后真正启动的 Claude Code 会话本身（那是 Claude Code 跟 Anthropic API 在通信，跟 recall 无关）。

仓库的 `.gitignore` 已经排除了所有数据库文件和日志，你 fork 之后随便提交都不会泄露聊天记录。

---

## 故障排查

**`recall` 命令找不到** — 装完之后要开一个新终端，或者 `source ~/.zshrc` 让 shell 函数生效。

**Web 服务器起不来 / 端口被占用** — 用别的端口装：`RECALL_PORT=9999 ./install.sh`，或者临时跑 `recall --web --port 9999`。

**索引不更新** — 看日志 `tail -f ~/.recall/logs/indexer.log`。手动触发：`recall --reindex` 或 `launchctl kickstart -k gui/$(id -u)/com.recall.indexer`。

**某个会话 resume 不进去** — `claude --resume <id>` 要求原项目目录还存在。如果你删了项目目录，会话还能在 web 里看，但不能 resume。

**点"在终端打开"没反应** — macOS 第一次会弹权限请求，同意"允许 osascript 控制 Terminal"。如果没弹也没反应，看 `~/.recall/logs/web.log`。

**中文搜索结果不对** — recall 用 SQL `LIKE` 做关键词匹配，对任何语言都有效。如果你看到奇怪结果，提个 issue。

**想排除某些项目不索引** — 编辑 `~/.recall/config.json`，在 `exclude_projects` 数组里加项目目录名（编码后的，比如 `-Users-foo-some-project`）。

**怎么完全删除数据** — `./install.sh --uninstall` 之后再 `rm -rf ~/.recall/`。

---

## 卸载

```bash
./install.sh --uninstall
```

会移除：launchd 任务、shell 函数、Claude Code skill。

数据目录 `~/.recall/` 会被保留——如果你确认要清空，手动 `rm -rf ~/.recall/`。

---

## 依赖

只依赖 macOS / Linux 系统自带的东西：

- **Python 3** （>= 3.10，用了一些 type hint）
- **SQLite 3** （Python 自带 `sqlite3` 模块）
- **`claude` CLI** （Claude Code 本体，没装的话装个）

不需要 pip install 任何东西，没有 venv，没有 node_modules。打开就能跑。

---

## License

MIT

---

## 贡献

issue 和 PR 欢迎。

如果你的 Claude Code 工作流里有 recall 解决不了的痛点，告诉我，可能是个值得加的功能。
