# Pi Modes

Pi Modes 是一个面向 macOS 的 Pi 扩展，支持并行子任务、持续目标、自动验收和会话恢复。新目标默认不限制时间和 Token 用量，可用 `/goal pause` 暂停。首次使用请先阅读[安装和维护](#安装和维护)。

在项目目录运行 `pi`。已经打开的会话可在空闲时执行 `/reload`。新会话默认 High，原有模型、接口、联网搜索、用量、余额和速度显示继续使用。切换模式只影响当前会话。会话历史会记住推理档和工作流开关。

## 快速开始

| Pi 命令 | 主模型推理 | 工作方式 |
|---|---|---|
| `/normal` | High | 暂停进行中的目标，关闭工作流，回到普通模式 |
| `/ultra` | Max | 自动选择分析深度，子 Agent 并发数不限 |
| `/persistent` | High | 把下一条普通消息设为持续目标，由主 Agent 执行 |
| `/ultra-persistent` | Max | 把下一条普通消息设为持续目标，子 Agent 并发数不限 |

也可以从终端启动 `pi --ultra`、`pi --persistent` 或 `pi --ultra-persistent`。只选一个开关。模型不支持指定推理等级时，Pi 可能降低等级，以 HUD 和服务商实际支持为准。

启动持续模式后，HUD 显示 `Ready`。直接输入自然语言任务即可。需要设置验收命令、交付物或预算时，把选项和任务写在同一条斜杠命令里。例如在 Swift Package 项目中执行以下命令。

```text
/ultra-persistent --tokens 300k --wall 2h --verify "swift test" 修复失败测试，为修复补充回归测试，保留已有功能，最后总结修改及测试结果。
```

要让子 Agent 分工，可以明确说明各自的检查范围，例如“并行检查实现和测试覆盖，最后由主 Agent 整合并运行测试”。小任务可能由主 Agent 直接完成。工作流使用真实工具和本机文件权限。并行改代码时优先让写入任务用独立 Git worktree。

两个 Ultra 模式的子 Agent 并发数和每个新工作流的累计调用次数均默认不限。可以在工作流中用 `maxAgents` 指定累计上限，恢复时沿用已保存的上限，已缓存的结果不会重复计数。单组 `parallel()` 仍有 1,024 个分支的结构限制，可分多组执行。实际运行还取决于任务依赖、工作流日志容量、本机资源和服务商限流。

- `/modes` 查看当前模式、推理等级和当前分支的子 Agent 总用量。HUD 中 `Agents 2/∞` 表示当前有两个子 Agent 在执行，并发数不限。`W1` 为第一个上下文阶段，时间和 token 为当前目标累计值。
- `/workflows` 或 F6 查看工作流和每个子任务的状态。`/workflows abort` 中止工作流。要停止整个持续目标，用 `/goal pause`。
- `/ultracode deep` 强制深入分析和交叉验证。`/ultracode auto` 恢复自适应。它们只调整工作流深度，主模型推理等级由模式或 Pi 自身控制。
- `/goal status` 查看验收、预算与阻塞信息。`/goal pause` 暂停，`/goal resume` 继续，`/goal clear` 清除当前目标。首次运行的流程不需要另开 `/persist`，该命令属于兼容 Astra 的模型配置。
- 一个持续目标完成后自动停止。Persistent 返回普通工作方式，Ultra ∞ 保留 Ultra。需要再执行一个持续目标时重新输入对应命令。希望保留 Ultra 时也可直接用 `/goal 新目标`。
- `/modes notify off` 或 `/modes notify on` 控制本会话的 macOS 通知。只发送固定的完成、阻塞或额度状态。系统通知权限、专注模式会影响横幅。设置环境变量 `PI_MODES_NOTIFY=0` 可对进程关闭通知。

## 验收、预算和恢复

- 新目标默认 **不限 Token、不限活动时间、不限上下文交接次数**。自动交接保持开启。连续 **10 次**无进展会阻塞目标，判定包括相同的验收失败、重复或空回复，以及工作区未变且没有工具活动的连续回复。纯文本比较会先建立基线。
- 单次目标可用 `--tokens`、`--wall`、`--waves` 和 `--no-progress` 覆盖默认值。历史目标沿用已保存的设置。要在恢复时取消已暂停目标的三项预算，可用 `/goal resume --tokens 0 --wall 0 --waves 0`。已消耗的用量保留。
- 默认没有总费用或时长上限。只要任务持续产生进展，就可能继续消耗 API 额度。可用 `/goal pause` 手动暂停。
- 目标统计合并主模型和工作流子 Agent 上报的用量，包括已报告的缓存 token。用量在收到响应时计算，已经发出的请求可能超限。服务商计费、未上报的用量、独立程序、手动选择的额外分类器和外部工具费用无法由此硬性限制。普通 Ultra 没有目标预算，给它加目标后才启用。
- `--verify` 会在当前项目目录以你的权限反复执行 shell 命令，只填可信、可重复执行的检查。可以重复给出多个检查以及 `--deliverable 相对路径`。请让检查覆盖完整目标。没有自动检查时，由模型根据证据主动报告完成。裸命令后的下一条普通消息按原文作为目标，文本里的 `--verify` 不会自动执行。
- 在原项目目录用 `pi -r` 选中历史会话，检查 `/goal status`，然后用 `/goal resume` 继续。重载、重新打开或切换分支时，正在执行的目标会以暂停状态恢复。依赖保存到磁盘的会话，`--no-session` 不支持崩溃恢复。突然中断可能丢失最后一次写盘后的进度。检查已经产生的外部副作用后再恢复。

## 关闭终端后继续

在项目目录运行 `pi-bg open paper --ultra-persistent`，进入 Pi 后输入任务。按 **Ctrl+A**，松开后按 **D**，即可离开并保留运行中的会话。重新连接用 `pi-bg attach paper`，列出会话用 `pi-bg list`，退出 Pi 用 `/quit`。

后台使用 macOS 自带的 GNU Screen。会话名只用字母、数字、下划线和短横线。每个正在运行的项目用不同名称。电脑需要保持唤醒和登录。这个工具不设置开机启动，不阻止睡眠。没有活动会话时不会保持模型联网。

## 安装和维护

本仓库包含扩展源码、构建脚本和本地测试。安装前请准备好 Pi、Node.js 与 npm、Python 3 和 Git。安装脚本读取已有的 `~/.pi/agent/settings.json` 和 `~/.pi/agent/footer.json`，后者需包含 pi-footer 的 `lines` 布局。仓库不包含模型凭据或个人配置。

在终端运行以下命令，不需要登录 GitHub。安装脚本会先备份现有设置，随后更新扩展、启动器和页脚布局。

```bash
git clone https://github.com/BennettL569/pi-modes.git
cd pi-modes
python3 -B scripts/install.py
```

运行副本在 `~/.pi/agent/extensions/pi-modes/`，启动器在 `~/.local/bin/pi-bg`。扩展由 Pi 自动加载，因此 `pi list` 仍只列出原有 npm 包。安装副本独立于外置盘。不要重复安装同名工作流或目标扩展，以免注册重复命令。

使用 [pi-ultracode 0.11.2](https://github.com/ekil1100/pi-ultracode/blob/main/README.zh-CN.md) 和 [pi-persistent 1.2.0](https://github.com/amidrent/pi-persistent)。构建脚本核对 npm 压缩包 SHA-256，保留上游版权文件并在本地应用有版本校验的改动。默认关闭自动把子任务发给其他服务进行推理等级分类的功能。手动使用 `/ultracode model` 指定分类服务前，请确认可以向该服务提供子任务信息。

从本目录运行以下维护命令。测试脚本使用独立临时配置和本机模拟模型，无需 API 密钥。

```bash
python3 -B tests/rpc.py "$HOME/.pi/agent/extensions/pi-modes"
python3 -B tests/tui.py "$HOME/.pi/agent/extensions/pi-modes"
python3 -B tests/limits.py "$HOME/.pi/agent/extensions/pi-modes"
```

修改源码后运行 `python3 -B scripts/install.py` 重新构建、备份并更新。回退用 `python3 -B scripts/uninstall.py`，再重启 Pi。脚本将运行副本移至 `~/.pi/backups/`，保留会话记录和无关配置。已启动的进程需要先完成或暂停任务。

## 许可证

本项目采用 [MIT](LICENSE) 许可证。构建时下载的 pi-ultracode 和 pi-persistent 也采用 MIT 许可证，版权归各自作者所有。
