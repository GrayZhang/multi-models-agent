# 问题

我准备做一个本地多模型交叉审稿工具，用 ChatGPT 和 Claude 互相挑错、修订，最后给我一个更可靠的答案。请帮我判断第一版技术方案应该怎么设计。

# 背景

我暂时不想使用 OpenAI / Anthropic API，希望优先复用 ChatGPT 网页账号、Claude 网页账号、Codex 和 Claude Code。现在最痛苦的是需要在两个网页之间复制、截图、整理上下文，反复 3-4 轮很耗时。

# 初稿

第一版可以做成本地 CLI。用户把问题和 ChatGPT 初答放进 input.md，CLI 生成 Claude 审稿 prompt。用户把 Claude 回答保存回来后，CLI 再生成 ChatGPT 修订 prompt。所有轮次保存为 Markdown，最终由 Codex 或 ChatGPT 综合成 final.md。暂时不做浏览器自动化，避免网页 DOM 变化导致不稳定。

# 希望重点检查

- 这个 MVP 是否过于手动
- 是否应该第一版就接 Codex CLI / Claude Code CLI
- 文件结构是否足够简单
- 哪些部分可以延后
