# zdty-fabricate

浙大体艺（ChingoItemZDTY 6.0.3）本地脚本，不依赖已安装的 App，也没有 GUI。  
Python 3.9+，macOS / Linux / Windows 均可。

## 安装（一次性）

```bash
pip install -r requirements.txt
```

需要 `pycryptodome`、`unicorn`、`pyelftools`（签名模拟）、`playwright`（浏览器登录）；请求用系统的 `curl`。

## 基本用法

```bash
# 1. 打开浙大统一身份认证，登录后自动抓取 token/secret 写入 config.json
python3 zdty.py login

# 2. 看看登录状态和本学期记录数
python3 zdty.py check

# 3. 覆盖提交一条已有记录（自动查它的 beginTime，只用给 sportId）
python3 zdty.py submit <sportId>
```

如果登录时报 Playwright/浏览器不可用，可以用手动模式：

```bash
python3 zdty.py login --manual
```

会打开系统默认浏览器；登录成功后切到 appLogin 页面，查看源码，把含 `jwtToken` 或 `getUserName` 的那一行粘贴回车即可。

## 新领了 sportId 还没提交

新领的 ID 要等运动时长结束后再交，并带上领取时间：

```bash
python3 zdty.py submit <sportId> "2026-12-31 22:27:00"
```

不确定就先本地预览，不会提交：

```bash
python3 zdty.py show
python3 zdty.py show <sportId> "2026-12-31 22:27:00"
```

`show` 会生成到 `records/<sportId>.json`。

## 文件

- `zdty.py`：**日常只用这个**，四个子命令 `login` / `check` / `show` / `submit`
- `zdty_fabricate.py`：运动数据生成（需要细调 `--target-km`/`--pace`/`--seed` 时才直接用）
- `zdty_sign.py`：签名、GET、提交
- `zdty_login.py`：CAS 登录抓取
- `track_source.py`：东操场轨迹源
- `cgapi/`：timestamp 模拟器与 `.so`
- `config.example.json`：配置模板；实际 `config.json`、`records/` 不进 git

## 注意

- `config.json` 里的 `token`/`secret` 失效（服务端返回 `code 2001`）时，重新 `python3 zdty.py login`。
- 提交成功只代表 `isValid=1 / checkStatus=0 待审核`，最终由服务端审核决定。
- 默认里程 3.00~3.20km、配速 6'40''~7'50''/km；轨迹为东操场 GCJ-02。
- 只覆盖已有 sportId，不负责领新 ID、预判或传感器上传。
