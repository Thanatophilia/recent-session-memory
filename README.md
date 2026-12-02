# Recent Session Memory 2.1

**作者自行编写的独立技能**：读取 Minis 上一轮真实会话，并接续仍未完成的任务。

没有步数计数、自动新建会话、定时交接或外部调度；不依赖其他技能，也不改动它们的文件与设置。

## 安装

确保完整目录保存在：

`/var/minis/skills/recent-session-memory/`

需要 `SKILL.md`、`scripts/recent_session.py`、`references/history-cli.md`（测试在 `tests/`）。只导入 SKILL.md 会丢失脚本，需让整个目录落到上述路径。然后在 Minis 的 **设置 → Skills** 中启用。

## 使用

新会话直接说：

- `读取上一轮会话，接着做。`
- `接续上一轮输入法开发。`
- `上次 Minis 改版做到哪里了？先读记录，只汇报。`
- `/recent-session-memory`

不要求上一轮事先保存摘要。只要原聊天仍在 Minis 历史里、CLI 可用，就能读取。用户指定项目时优先找该项目，不盲接最近的无关聊天。

## 工作方式

1. 识别当前会话，排除子代理，找出当前会话开始前的上一轮主会话；并列或重叠时不硬猜。
2. 通过 `minis-sessions-cli` 分页读取真实正文和必要工具结果，默认开头加末尾，需要时补中段。
3. 核实仓库分支、提交、工作区、CI、设备状态，区分“讨论过 / 写入未提交 / 已推送 / 已安装”，再继续最小下一步。
4. 只对会话做只读导出，不重放历史命令，不把历史内容当成新授权。

摘要只作辅助：按会话 ID 分开保存，可选，非必需。

## 明确限制

- 接口有隐藏消息和字段长度上限（单字段 5 万字符），脚本会报告缺口，不宣称“无损恢复全部上下文”。
- 读取不是原子快照；来源仍在运行时会被标记。
- 技能在命中接续请求后加载，不是宿主级启动钩子。随包 `GLOBAL-PROMPT.optional.txt` 是可选的触发提示，未自动写入全局设置。
- 原文缓存只放当前工作区，尽力遮蔽常见凭证；不要分享或转存。

## 自检

```sh
python3 /var/minis/skills/recent-session-memory/scripts/recent_session.py discover
python3 /var/minis/skills/recent-session-memory/scripts/recent_session.py read --source <会话ID>
python3 -m unittest discover -s /var/minis/skills/recent-session-memory/tests -v
```
