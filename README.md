# Parcel · Amazon 采集工作台

[下载 V7.4 Windows x64](https://github.com/kironlie168/Parcel/releases/download/v7.4/ParcelV7.4-Windows-x64.zip) · [快速上手](V7/quickstart.txt) · [功能说明](V7/README.md)

解压整个安装包，保留同级的 `_internal` 文件夹，运行 `ParcelV7.exe`。需要本机安装 Google Chrome。使用卖家精灵辅助判断时，在独立工作区内安装插件并登录。

V7.4 会根据卖家精灵配送信息的加载情况调整等待时间。复查后配送识别率仍低于 50% 的页面可在「待复查」中补采，已确认合格的 ASIN 正常保存。

程序优先连续采集同一关键词，保留下一页参数并核对页码。若只采到第一页，请检查「采集设置」中的每词页数和主界面的本轮上限。

商品池自动发送默认关闭。使用前请核对接收服务地址。不要将任务库、浏览器工作区或登录信息提交到仓库。

## 在 Windows 上运行源码

以下命令在仓库根目录的 PowerShell 中执行。构建使用 Python 3.14 x64。

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r V7\requirements.txt playwright==1.66.1 pyinstaller==6.22.3
.\.venv\Scripts\python.exe V7\app.py
```

## 测试及打包

```powershell
Set-Location V7
..\.venv\Scripts\python.exe -X utf8 -m unittest test_v7 test_pool
..\.venv\Scripts\python.exe -X utf8 ui_check.py
.\build.ps1
```

构建产物位于 `V7/dist/`。下载版数据位于 `%LOCALAPPDATA%\ParcelV7\data`，源码版使用 `V7/data`。
