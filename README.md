# iMag 自定义 rootfs 指南（iPhone 7 / iOS 12.0，Windows 原生）

在 **Windows** 上直接修改 iOS 12.0 的 APFS rootfs 镜像（不需要 macOS、不需要挂载 APFS），
重打包成可刷机的自定义 IPSW，用 checkm8 + turdus 恢复到 iPhone 7，再 tethered 引导启动。

> 状态：已在 **iPhone 7（iPhone9,1 / D10AP，iOS 12.0 16A366）** 上完整实测通过：
> 注入文件与三份激活票据 → 恢复 `Restore Finished / EXIT=0` → tethered 启动 → Setup Assistant
> **不出现"正在激活 iPhone"**，直接进入"数据与隐私"→ 激活通过。
> 套件只包含工具源码和步骤，**不附带任何 Apple 固件或提取出的票据**。

---

## 0. 前置条件

- **设备**：iPhone 7（`iPhone9,1` / `iPhone9,3`，A10）。其它机型/系统版本原理相同但未验证（dmg 条目名、镜像结构可能不同）。
- **主机**：Windows 10/11 x64（管理员权限）、Python 3.10+（仅跑本仓库 scripts）、Git Bash 或 cmd。
- **固件**：官方 `iPhone_7_12.0_16A366_Restore.ipsw`（3.34GB），以及可用的一份当前已签名版本 IPSW（iPhone9,1 目前是 15.8.8，供本地 CDN 使用）。
- **空间**：至少 ~20GB 可用（原始 APFS 镜像 4.6GB + 工作副本 4.6GB + 两个 IPSW）。
- **警告**：恢复会**清空手机全部数据**；每次重启都要 **tethered 引导**（DFU + Windows）；基带固件保持当前版本、无法降级。

## 1. 需要的工具（均需自行编译）

| 工具 | 用途 | 源码 |
|---|---|---|
| `imag-apfs` / `imag-dmg` / `imag-ipsw` | APFS rootfs 编辑、OS dmg 重打包/校验、IPSW 替换 | <https://github.com/Magpie0817/imag-apfs>（`cmd/imag-apfs`、`cmd/imag-dmg`、`cmd/imag-ipsw`，Go 构建：`go build ./cmd/imag-apfs` 等） |
| `imagxhci` 驱动 + `xtest` + `imagxhci-setup` | xHCI 内核驱动（接管控制器）与 checkm8/工具 | <https://github.com/Magpie0817/imagxhci> |
| `turdus_merula`、`usbmuxd_lite`、`sendboot`、`sendpongo`、`tetherpongo`、`turdusra1n` | Windows 版恢复/引导工具链 | <https://github.com/Magpie0817/turduswin> |
| 本仓库 `scripts/` | IPSW→APFS 提取、本地 CDN、SSH 辅助 | 本仓库 |

> 提醒：`imag-dmg` 必须用当前版本（重建时会重映射 zero/terminator 描述符的 `compOff` 并重算 `nsiz` 的 SHA‑1/SHA‑256摘要，见第 4 步）。

## 2. 流程总览

```
官方 IPSW ──(scripts/ipsw_extract_apfs.py)──▶ rootfs12_apfs.bin
cp rootfs12_apfs.bin rootfs12_work.bin
imag-apfs rootfs12_work.bin script edit.txt          # 改 rootfs
imag-dmg  rebuild <IPSW> 048-09162-232.dmg rootfs12_work.bin custom_os.dmg
imag-dmg  verify  custom_os.dmg rootfs12_work.bin
imag-ipsw replace <IPSW> 048-09162-232.dmg custom_os.dmg custom_ipsw.ipsw
turdus_merula -d -o -y -P --api-url http://127.0.0.1:8765 custom_ipsw.ipsw   # 恢复（清空设备）
# 之后：apwn13L → sendboot → sendpongo → tetherpongo  启动 12.0
```

## 3. 提取原始 rootfs 镜像

```bash
python scripts/ipsw_extract_apfs.py iPhone_7_12.0_16A366_Restore.ipsw rootfs12_apfs.bin
```

- 自动找 IPSW 里最大的 `.dmg`（12.0 是 `048-09162-232.dmg`），解析 UDIF（koly + blkx），把 `Apple_APFS` 分区流式解成 raw 镜像。
- 结果 **4,603,252,736 字节**；已在 12.0 固件上核对：与另一路工具提取的镜像 **md5 完全一致**，耗时约 25 秒。

```bash
copy rootfs12_apfs.bin rootfs12_work.bin
```

## 4. 修改 rootfs（imag-apfs）

`imag-apfs <image> script <file>` 一次事务（`--no-commit` 可先预览，出错自动回滚）。
脚本语法见 `examples/edit_rootfs_example.txt`，摘要：

```
mkdir /imagxhci_test
write /imagxhci_test/hello.txt hello from imag-apfs
put D:/tickets/activation_record.plist /private/var/mobile/Library/mad/activation_records/activation_record.plist --mode 0644
rm  /path/old.txt
mv  /a /b
```

- 文本 `write` 自动补 `\n`；`put` 支持 `--mode 0644`、`--create-only`。
- 也支持单条子命令：`info`、`df [--chunks]`、`ls`、`cat`、`extract`、`put`、`write`、`mkdir`、`rm`、`mv`。
- 限制：不能直接覆盖 decmpfs 压缩文件（先 `rm` 再 `put`）。
- Git Bash 下建议 `MSYS_NO_PATHCONV=1`（否则 `/路径` 会被改写成 `C:/...`）。
- 关于 `/private/var`：往 rootfs 的 `/private/var/...` 写的文件，在恢复后会出现在设备的 Data 卷（我们实测写入的激活票据恢复后 md5 一致）；Data 卷本体由恢复时设备生成，不在 dmg 里。

## 5. 重打包 OS dmg（imag-dmg）

```bash
imag-dmg rebuild iPhone_7_12.0_16A366_Restore.ipsw 048-09162-232.dmg rootfs12_work.bin custom_os.dmg
imag-dmg verify custom_os.dmg rootfs12_work.bin
```

- 直接读 IPSW 里 stored 的 dmg，4,174 个 chunk 只重压变化的，其余原样拷贝（约 2 分钟）。
- **必须包含修复**：
  - `zero`/`terminator` 描述符的 `compOff` 要按新 data fork 重映射；
  - `nsiz` 里 part 1 的 `SHA-1-digest` / `SHA-256-digest` 要按新内容重算。
  缺任一项时恢复会在设备端 `Validating the filesystem` 阶段被 RST（`Unable to receive data from ASR`，host 已发约 274KB）。
- `imag-dmg verify` 应输出 `all checks passed`。

## 6. 生成自定义 IPSW（imag-ipsw）

```bash
imag-ipsw replace iPhone_7_12.0_16A366_Restore.ipsw 048-09162-232.dmg custom_os.dmg custom_ipsw.ipsw
```

逐条重写 zip，只替换 OS dmg（保持 stored），约 40 秒。

## 7. 安装驱动并恢复（⚠ 清空设备）

1. **驱动**：管理员运行 `imagxhci-setup.exe install`，`xtest.exe dfuserial` 能看到设备即就绪。
   若驱动更新或切换时卡住（华为电脑管家 `HiConnectivityService` 会否决 `CR_REMOVE_VETOED`）：临时停用该服务后 `forcebind.exe <hwid> imagxhci.inf` 手动绑定。
2. **DFU + pwn**：设备进 DFU，`xtest.exe apwn13L 1` 直到 `OK: PWND:[yolo]`。
3. **本地 CDN**（解决 Windows 上 libfragmentzip 打不开 Apple https 直链的 `Could not open fragmentzip`）：

   ```bash
   python scripts/turdus_cdn.py            # 127.0.0.1:8765 / 8766
   # 或指定本地 15.8.8 IPSW： python scripts/turdus_cdn.py D:\ipsw\iPhone_4.7_P3_15.8.8_19H422_Restore.ipsw
   ```
4. **usbmuxd_lite，务必限速 3.5MB/s**（不限速时 ASR 上传约 20% 处设备沉默卡死；约 3.6MB/s 可稳定传完 ~14 分钟）：

   ```bash
   set USBMUXD_LITE_RATE_KBPS=3500
   usbmuxd_lite.exe
   ```
5. **恢复**（Git Bash 示例）：

   ```bash
   LIBIRECOVERY_DEBUG_LEVEL=1 TURDUS_NO_AUTO_PWN=1 USBMUXD_SOCKET_ADDRESS=127.0.0.1:27016 \
     ./turdus_merula.exe -d -o -y -P --api-url http://127.0.0.1:8765 custom_ipsw.ipsw > restore.log 2>&1
   ```
   参数：`-o` = tethered 模式（不需要目标版本 SHSH，使用当前仍签名的票据组合）；`-y` 非交互；`-P` 保留基带策略（当前 15.8.8）；`-d` 调试日志；`--api-url` 指向本地 CDN。
   - 成功标志：日志出现 `Restore Finished` / `DONE` / `EXIT=0`。
   - 恢复完设备会自动停在 Recovery（无 SHSH 的 tether 降级属于预期）。
   - `SEP exploit` 一步约 50% 概率失败（`@AA` 后重枚举 PongoOS 或 `uploadKpfModule Unable to find device`）：重进 DFU 整轮重来即可。

## 8. Tethered 引导 12.0

12.0 的 personalized iBoot/SEP img4 在恢复时由 turdus 保存到 `image4/`：
`<ECID>-iPhone9,1-12.0-iBoot.img4`、`<ECID>-iPhone9,1-signed-SEP.img4`、`<ECID>-iPhone9,1-12.0-SEP.im4p`。

```bash
# 设备在 DFU（干净 DFU，IBFL:3C）：
set A10_TETHER=1 & set A10_PFFLAG_D=1 & xtest.exe apwn13L 1        # → OK: PWND:[yolo]
sendboot.exe  <ECID>-iPhone9,1-12.0-iBoot.img4                     # → YOLO:checkra1n DFU
sendpongo.exe                                                      # → PongoOS 2.6.3
tetherpongo.exe <ECID>-iPhone9,1-signed-SEP.img4 <ECID>-iPhone9,1-12.0-SEP.im4p   # → bootux
```

- `sendboot` / `sendpongo` / `tetherpongo` 需要 PATH 里有 MSYS2 的 `mingw64/bin`（DLL 依赖）。
- 启动后 usbmuxd 会看到设备以 `pid=12a8` 正常 iOS 模式挂载（普通 usbmuxd_lite 可直接观察）。
- 首次开机会有系统初始化进度条；之后进入 Setup Assistant。

### 可选：越狱 SSH

```bash
tetherpongo.exe --jailbreak --verbose <signed-SEP.img4> <12.0-SEP.im4p>
python cr_upload.py 27016 checkra1n.dmg     # 通过 usbmuxd 往设备端口 1337 传 bootstrap
python scripts/sshx.py --port 44 -- "id; uname -a"    # SSH 走 usbmux 端口 44，root/alpine
```

（`sshx.py` 依赖 `paramiko`；`cr_upload.py` 在 turduswin `tools/`。）
设备上没有 `reboot` 命令，可用 `launchctl reboot` 重启；重启后回到 Recovery，需重新进 DFU 走第 8 步。

## 9. 激活票据（可选）

三份文件（设备 Data 卷路径）：

| 文件 | 属主/权限 |
|---|---|
| `/private/var/mobile/Library/mad/activation_records/activation_record.plist` | `mobile:mobile 0644` |
| `/private/var/mobile/Library/FairPlay/iTunes_Control/iTunes/IC-Info.sisv` | `mobile:mobile 0644` |
| `/private/var/wireless/Library/Preferences/com.apple.commcenter.device_specific_nobackup.plist` | `_wireless:_wireless 0600` |

- 可从自己的、已正常激活的设备系统里提取（仅同一 ECID 有效；实测 iOS 15.8.8 的票据在 12.0 上可用）。
- 既可以打进 rootfs（第 4 步），也可以恢复后用越狱 SSH 写入（`scripts/catput.py <本地文件> <设备路径>`）。
- **Hello 界面不是激活失败的标志**：全新恢复后无论激活与否都会先显示 Hello 页；
  票据生效的表现是走完语言/地区/Wi‑Fi 后**不出现"正在激活 iPhone"**，直接进入"数据与隐私"。

## 10. 常见问题 / 踩过的坑

| 现象 | 原因 / 处理 |
|---|---|
| 恢复 `Validating the filesystem` 后被设备 RST（`Unable to receive data from ASR`，host 已发 ~274KB） | dmg 的 `zero/terminator` 描述符偏移未重映射、`nsiz` 摘要未重算 → 用新版 `imag-dmg rebuild` |
| ASR 文件系统上传到 18–23% 设备停止 ACK（usbmuxd 日志冻结） | usbmuxd 没限速 → `USBMUXD_LITE_RATE_KBPS=3500`；限速后稳定 ~3.6MB/s |
| `Could not open fragmentzip` | turdus 直连 Apple CDN 失败 → `turdus_cdn.py` 本地 CDN + `--api-url http://127.0.0.1:8765` |
| SEP pwn 约 50% 失败 | 失败会重入 PongoOS 且 upload 会话不可用，只能重进 DFU 重来 |
| 主机 `xtest dfuserial` 无输出 / `EnableSlot nt=C00000B5`、ErrorSlot 耗尽 | xHCI 控制器重枚举卡死：停 usbmuxd → PnP 重启控制器；反复几次后重启 Windows |
| 某次工具卡死 4 分钟、进程杀不掉、所有 IOCTL 排队 | 驱动把长超时请求（60s）重试 4 次堵死 KMDF 串行队列 → 用 2027‑01‑01 后修复的驱动（单次上限 20s、长超时不重试） |
| 驱动换新后绑不上/重启后又回 Microsoft 驱动 | 华为电脑管家 `HiConnectivityService` 否决移除（`CR_REMOVE_VETOED`）→ 临时禁用后 `forcebind` 手动绑 |
| 设备/`pongo_console` 探测后恢复卡在 Pongo 阶段 | 主机侧别在 PongoOS/SEP 窗口频繁探测；新版 usbmuxd_lite 看到 pid=4141 会退避 60s |
| 恢复中日志很久不更新 | turdus 输出到文件是块缓冲；看 usbmuxd 日志/进程存活/设备屏幕判断进度 |
| 恢复中别并发 `xtest pid`/`dfuserial` | 会寻址/复位端口干扰 Pongo/恢复 |
| 多次恢复后设备卡 Recovery/DFU 不掉 | 用 Pongo 控制台发 `reset`，或重新按键进 DFU |

## 11. 限制

- 自定义 rootfs 只能改系统卷/预置文件；Data 卷由恢复时生成（但写进 rootfs 的 `/private/var` 文件实测能落到 Data 卷）。
- 基带固件无法降级，恢复时会用当前仍签名的最新技术版本（本流程用 15.8.8）——"新基带 + 旧系统"；基带本身不可回退。
- 产物是 tethered：每次开机都要 Windows + DFU + 第 8 步。
- 仅用于本人设备；不要分发 Apple 固件或提取出的激活票据。

## 12. 致谢与许可

- 工具链：`Magpie0817/imag-apfs`（fork 自 `go-filesystems/apfs`，BSD‑3）、`Magpie0817/turduswin`（turdus_merula / idevicerestore / libirecovery）、`Magpie0817/imagxhci`、checkra1n/pongoOS、checkm8 等。
- 本仓库文档与脚本：GPL‑3.0（见 `LICENSE`）。
