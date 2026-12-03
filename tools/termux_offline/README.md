# ARM64 Termux 离线界面测试包

解压 ZIP 后，在 Linux 或 WSL2 的普通用户终端运行 `./run.sh`。需要启用用户命名空间，宿主需安装 iproute2、util-linux 和 Chromium 或 Google Chrome。x86_64 宿主另需静态链接的 `qemu-aarch64`。桌面会话中浏览器与应用使用同一独立网络命名空间。

无桌面环境使用 `./run.sh --check`。该命令在无头浏览器中打开实际页面，完成检查后关闭测试环境。模拟器只启用环回接口。需要外部账号、在线数据或远程字体的功能在离线环境中不可用。测试使用临时数据目录。

ZIP 自带 ARM64 Termux 用户态及 Python 运行库，启动阶段无需下载依赖。

## 构建

构建环境为 Ubuntu 26.04 x86_64，使用 Python 3.14、Git、GNU binutils、dpkg、libLLVM 21 和 pkgconf。请从仓库根目录运行以下命令。

```sh
python3 tools/termux_offline/build.py --output dist/biliTickerBuy-termux-arm64-offline.zip
```

构建时下载并校验锁清单中的公开组件。业务源码取自当前 Git 提交。离线运行库使用 Termux Python 3.14、Gradio 6.19、Pydantic 2.14 和 Pillow 12。原生模块与 Android Bionic 链接。依赖下载只发生在构建机上。
