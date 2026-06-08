# ChatGPT 模拟修订

我接受 Claude 的核心批评：第一版不能只说“CLI”，要明确它是 manual relay CLI。

修订版方案：

1. `start input.md`：解析问题、背景、初稿和检查重点，创建任务目录，生成第一轮 prompt。
2. `add task --file answer.md`：写回当前模型回答，自动推进到下一步。
3. `status task`：显示当前流程、已完成轮次和下一步该发给哪个模型。
4. `synthesize task`：当裁判回答写回后生成 final.md；如果裁判还没写回，就生成一个整理模板。

第一版不做浏览器自动化，不承诺自动读取网页。用户只需要复制 `next-prompt.md` 到对应网页或工具，再把回答保存回来。

后续增强：

- 验证 `codex` 和 `claude` CLI 是否可非交互调用；
- 如果可行，新增 `cli_adapter`；
- 浏览器自动化只作为可选增强。
