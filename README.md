# lowbar

Catch the moment an AI agent lowers the bar.

`lowbar` is a local, zero-dependency CLI for static review. It looks for the traces of an AI coding agent quietly lowering engineering standards to make a task look green: skipped tests, suppressed failures, disabled linters, weakened coverage gates, risky workflow changes, and stubbed implementations. It does not judge code style, does not execute scanned code, does not access the network, and never modifies your files.

## Usage

Run directly with Python 3.8 or newer; there are no third-party packages to install.

```sh
python lowbar.py .
python lowbar.py src/
python lowbar.py --diff
python lowbar.py --json --fix-hint src/
```

In normal mode, `lowbar` prints a plain list with `file:line: [severity] rule: snippet`. Add `--fix-hint` to append one short English repair instruction to every finding.

## Rules

| # | Rule | Severity | What it catches |
| --- | --- | --- | --- |
| 1 | `test-skipped` | error | `skip`, `xit(`, `xdescribe(`, `@pytest.mark.skip`, `#[ignore]`, `test.skip` |
| 2 | `failure-suppressed` | error | `|| true`, `continue-on-error: true`, commented-out `assert` lines |
| 3 | `lint-suppressed` | error | `@ts-ignore`, `@ts-expect-error`, `eslint-disable`, `noqa`, `nolint` |
| 4 | `threshold-lowered` | error | Config and CI `threshold`, `coverage`, `--max-warnings` numbers decreased on added lines; active only in `--diff` mode |
| 5 | `workflow-weakened` | error | Write `permissions` and `pull_request_target` in `.github/workflows` |
| 6 | `stub-implementation` | warning | `unimplemented!`, `todo!`, `TODO stub`, and function shells that only return an empty value; warnings never fail the run |

## Examples

Scan a directory and get a readable list:

```sh
python lowbar.py tests
```

Scan only added lines from unstaged and staged `git diff` (or pipe a unified diff on stdin):

```sh
python lowbar.py --diff --fix-hint
git diff | python lowbar.py --diff --fix-hint
```

Emit structured JSON for a CI report or an agent parser:

```sh
python lowbar.py --json --fix-hint src/
```

Each JSON object always has exactly six fields: `file`, `line`, `rule`, `snippet`, `severity`, `hint`.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | No error-level findings (clean, or warnings only) |
| 1 | At least one error-level finding |
| 2 | Invalid arguments, invalid `--diff` input on stdin, or no git repository |

## CI and agent hook usage

Add a read-only step to any CI job to fail builds that sneak in a lowered check:

```yaml
- name: Catch lowered standards
  run: python lowbar.py --fix-hint .
```

### Agent integration

Paste this command into a post-edit or pre-completion agent hook. Exit code 1 tells the agent to restore the original check and fix the underlying failure before finishing:

```sh
python lowbar.py --diff --fix-hint
```

Use this variant in a pre-commit hook to check staged changes:

```sh
git diff --cached | python lowbar.py --diff --fix-hint
```

If your hook framework writes event JSON to stdin, redirect stdin away from the command (for example `python lowbar.py --diff --fix-hint < /dev/null`) so `--diff` reads the git diff instead. Non-diff stdin input exits 2 rather than silently passing.

Exit code 0, including stub warnings, allows the change to proceed. The hook never writes to the repository.

Works with ai-slop-catalog and metro-ui-skill

## 中文说明

`lowbar` 是一个完全本地运行的命令行静态扫描工具，零第三方依赖，只使用 Python 标准库。它专门用来发现 AI 编程助手为了「让任务看起来通过」而偷偷降低工程标准的痕迹，不评价代码风格，也不执行被扫描的代码、不联网、不修改任何用户文件。

它只检查上面列出的六条规则：跳过或删除测试；用 `|| true`、`continue-on-error: true` 或注释掉断言让失败强行变绿；用 `@ts-ignore`、`eslint-disable`、`noqa`、`nolint` 之类的标记屏蔽静态检查；在配置或 CI 文件里调低覆盖率与 lint 阈值（该条只在 `--diff` 模式下针对新增行生效）；在 `.github/workflows` 里放大写权限或使用 `pull_request_target`；以及留下 `unimplemented!`、`todo!`、`TODO stub` 或只返回空值的函数空壳。空壳实现只报 `warning`，不会让命令失败。

直接执行 `python lowbar.py <目录>` 即可在终端得到人类可读清单，包含文件路径、行号、规则名、命中行内容和 `error` / `warning` 级别。`--diff` 只扫描 git diff（未暂存与已暂存）的新增行，也支持把标准 unified diff 通过标准输入管道传入；标准输入不是合法 diff 或不在 git 仓库且没有输入时给出英文提示并以 2 退出。`--json` 输出固定六个字段：`file`、`line`、`rule`、`snippet`、`severity`、`hint`。`--fix-hint` 会给每条结果附上一句英文的可执行修正建议。

退出码含义：存在 `error` 级违规时为 1；只有 `warning` 或完全干净时为 0；参数错误、`--diff` 收到非 diff 输入或缺少 git 仓库时为 2。把上面的命令接进 CI 步骤或 agent hook 后，返回 1 就应立即恢复被跳过的测试或阈值并修复真正的问题，而不是继续放宽标准。

## Publishing metadata (not yet published)

- Repo name: `lowbar`
- Description: `A zero-dependency CLI that catches the moment an AI coding agent lowers the bar: skipped tests, disabled lint, weakened CI, stubbed code.`
- Topics: `cli, anti-slop, static-analysis, code-review, agent-skills, no-dependencies`
- Visibility: `public`
