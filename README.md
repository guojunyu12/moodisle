# 梗屿 Moodisle

梗屿是一个中英文表情包网站。你可以按角色和情绪找图，给自己的图片加字做表情，也可以粘贴一篇文章，让系统从图库或指定素材夹里为段落选图。

**在线体验**　[中文首页](https://gjy004.icu/moodisle/zh) · [表情包图库](https://gjy004.icu/moodisle/zh/memes) · [文章配图](https://gjy004.icu/moodisle/zh/match) · [表情制作器](https://gjy004.icu/moodisle/zh/generate)

## 主要功能

| 功能 | 可以做什么 |
| --- | --- |
| 搜索表情 | 搜角色、动作或聊天用语，例如「软糖狐生气」。可按格式和商用许可筛选，还能在详情页查看署名要求、复制或下载图片。 |
| 文章配图 | 粘贴正文，选择插图数量和素材范围。逐段预览、换图或移除，再导出 Markdown、复制到公众号编辑器，或下载图文卡。 |
| 制作表情 | 上传自己的参考图，或从图库选一张做同款。可以加字合成 PNG，配置图像模型后也能用描述生成新图。 |
| 私人图库 | 登录后可保存收藏、上传图片、找回作品。收藏的公共图片可按主题放进素材夹，写文章时就能只从这个夹里选图。 |

## 本地运行

推荐使用 **Python 3.10 或更高版本**。后端使用 Python 和 SQLite，图像处理依赖 Pillow。前端由同一个服务提供，启动网站无需安装 Node.js 或单独部署数据库。

先克隆仓库并进入目录。

```sh
git clone https://github.com/guojunyu12/moodisle.git
cd moodisle
```

**macOS / Linux**

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python server.py --host 127.0.0.1 --port 4173
```

**Windows PowerShell**

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe server.py --host 127.0.0.1 --port 4173
```

打开 [本地中文首页](http://127.0.0.1:4173/zh)。首次启动会自动创建 `data/moodisle.sqlite3` 和 `data/media/`。在终端按 `Ctrl+C` 可停止服务。

### 第一次试用

公开仓库只分发源码。全新克隆的公共图库为空，启动服务无需 API Key。想先做出一张图，可以在本地注册账号，打开[本地表情制作器](http://127.0.0.1:4173/zh/generate)，上传自己的图片，填写配文，用本地模板合成 PNG。

要在本地搜索公共图片或给文章配图，请将有权使用的图片放在 `public/assets/` 下，并在 `public/catalog.json` 中登记对应的素材记录。私人账号上传的图片仅保存在自己的图库中。想直接体验带素材的搜索和配图，可以使用[在线图库](https://gjy004.icu/moodisle/zh/memes)和[在线文章配图](https://gjy004.icu/moodisle/zh/match)。

<details>
<summary>用一张自己的图片试跑本地公共图库</summary>

创建 `public/assets/`，把一张自己的 PNG 命名为 `work-done.png` 放进去。新建 `public/catalog.json`，填入下面的数组，并按图片实际情况修改标题、尺寸和使用许可。

```json
[
  {
    "id": "work-done",
    "title": "准时下班",
    "src": "/assets/work-done.png",
    "kind": "meme",
    "category": "work",
    "tags": ["下班", "收工"],
    "scene": "结束一天的工作，准备回家。",
    "width": 512,
    "height": 512,
    "license": "仅供个人使用",
    "commercial": false
  }
]
```

刷新页面后，在[本地图库搜索「下班」](http://127.0.0.1:4173/zh/search?q=下班)即可看到这张图。登录后也可以收藏它，再从素材夹给文章配图。

</details>

云端 AI 配图与生图、邮件验证码和第三方登录需要各自的服务配置。密钥通过运行服务的环境变量提供，请勿写入源码。
