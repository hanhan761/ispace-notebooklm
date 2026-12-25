"""Preview or upload selected lecture files, never the whole workspace."""
import argparse
import asyncio
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

AUDIO = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"}
SECRET = re.compile(r"(?i)cookie|api[_-]?key|storage_state|授权|凭据|密钥|密码|token")


def notebook_id(value):
    u = urlsplit(value)
    if u.scheme:
        if u.scheme != "https" or u.netloc not in {"notebooklm.google.com", "notebook.google.com"}:
            raise ValueError("请使用 Google NotebookLM 链接")
        value = u.path.rstrip("/").split("/notebook/")[-1]
    return str(UUID(value))


def select(folder, kind):
    paths = []
    for p in sorted(folder.iterdir()):
        if p.is_symlink() or not p.is_file() or p.name.startswith("."):
            continue
        if kind == "txt":
            if p.suffix.lower() != ".txt" or not re.match(r"^\d+[ _.-]", p.name):
                continue
            text = p.read_text("utf-8-sig")
            cookie_line = re.fullmatch(r"[^=;\s]+=[^;\r\n]*(?:;\s*[^=;\s]+=[^;\r\n]*)+;?", text.strip())
            if not text.strip() or cookie_line or re.search(
                    r"(?i)sk-[a-z0-9_-]{20,}|(?:cookie|authorization)\s*:|"
                    r"(?:sessionid|session|sid|token|api_key)\s*=|# Netscape HTTP Cookie|"
                    r"https://notebook(?:lm)?\.google\.com/notebook/", text):
                raise ValueError("发现空文本、凭据或笔记本分享链接，请先整理输入目录")
        elif p.suffix.lower() not in AUDIO:
            continue
        if SECRET.search(p.name) or not p.stat().st_size:
            raise ValueError("请勿混入密钥、会话文件或空文件")
        paths.append(p)
    if not paths:
        raise ValueError("没有候选文件。TXT 文件名应以课次数字和空格、点、连字符或下划线开头")
    return paths


async def sync(client, book, paths):
    remote = await client.sources.list(book, strict=True)
    for p in paths:
        found = [s for s in remote if s.title == p.name]
        if found:
            if len(found) != 1 or not found[0].is_ready:
                raise ValueError("同名来源重复或未就绪，请到笔记本核对：" + p.name)
            print("同名已存在，未验证内容，跳过", p.name)
            continue
        print("正在添加", p.name, flush=True)
        source = await client.sources.add_file(book, p, title=p.name, wait=True, wait_timeout=900)
        if not source.is_ready or source.title != p.name:
            raise ValueError("来源名称或处理状态异常，请先检查笔记本")
        print("就绪", p.name, flush=True)
    final = await client.sources.list(book, strict=True)
    for p in paths:
        matches = [s for s in final if s.title == p.name]
        if len(matches) != 1 or not matches[0].is_ready:
            raise ValueError("回查未通过，请在网页核对：" + p.name)
    print("核对通过，已就绪来源数：", len(paths))


async def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--folder", type=Path, required=True)
    p.add_argument("--kind", choices=("txt", "audio"), default="txt")
    p.add_argument("--notebook", required=True)
    p.add_argument("--upload", action="store_true", help="执行上传；不加此选项只列出本地文件")
    args = p.parse_args()
    book = notebook_id(args.notebook)
    paths = select(args.folder, args.kind)
    for path in paths:
        print(path.name, path.stat().st_size, "bytes")
    print(f"共 {len(paths)} 个文件，目标 …{book[-6:]}")
    if args.upload:
        from notebooklm import NotebookLMClient
        async with NotebookLMClient.from_storage(rate_limit_max_retries=0,
                                                 server_error_max_retries=0) as client:
            await sync(client, book, paths)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except ValueError as exc:
        sys.exit(str(exc) if type(exc) is ValueError else "输入格式错误")
    except Exception as exc:
        sys.exit(type(exc).__name__ + "：导入未完成。先在 NotebookLM 核对来源、授权和配额，再续跑。")
