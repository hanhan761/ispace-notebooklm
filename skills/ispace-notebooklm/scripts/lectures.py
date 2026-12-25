"""Read an authorized XJTU iSpace catalog; send only signed media URLs to Paraformer."""
import argparse
import csv
import http.cookiejar
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

import requests

LMS = "https://ispace.xjtu.edu.cn"
MODEL = "paraformer-v2"
TIMEOUT = (10, 60)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def discover(path, course=None):
    # Never replay a captured request, header, body, host or arbitrary query.
    ids = set()
    for entry in json.loads(path.read_text("utf-8-sig"))["log"]["entries"]:
        url = urlsplit(entry["request"]["url"])
        match = re.fullmatch(r"/api/course/([0-9]+)/coursewares/?", url.path)
        if match and url.scheme == "https" and url.netloc == "ispace.xjtu.edu.cn":
            ids.add(match[1])
    if course:
        require(course in ids, "所选课程不在该 HAR 中")
        return course
    require(len(ids) == 1, "请在录播目录重新抓包或用 --course 选择：" + ", ".join(sorted(ids)))
    return ids.pop()


def school(cookie, course):
    session = requests.Session()
    raw = cookie.read_text("utf-8-sig").strip()
    if raw.startswith(("# Netscape", "# HTTP Cookie")):
        jar = http.cookiejar.MozillaCookieJar(str(cookie))
        jar.load(ignore_discard=True)
        # Narrow parent-domain cookies to the school application.
        pairs = [(c.name, c.value) for c in jar
                 if c.domain.lstrip(".") in {"ispace.xjtu.edu.cn", "xjtu.edu.cn"}]
    else:
        require("\n" not in raw, "Cookie 应为单行 Cookie 请求头或 Netscape 文件")
        pairs = [item.strip().split("=", 1) for item in
                 re.sub("^Cookie: *", "", raw, flags=re.I).split(";") if "=" in item]
    require(pairs, "未找到可用 Cookie")
    for key, value in pairs:
        session.cookies.set(key, value, domain="ispace.xjtu.edu.cn", secure=True)
    session.headers.update({"Referer": f"{LMS}/course/{course}/lesson", "Accept": "application/json"})
    return session


def get_json(session, url, **kwargs):
    r = session.get(url, allow_redirects=False, timeout=TIMEOUT, **kwargs)
    require(r.status_code == 200, f"读取失败 HTTP {r.status_code}，检查登录或服务权限")
    return r.json()


def catalog(session, course):
    rows = []
    conditions = {"category": "lesson", "class_ids": [],
                  "itemsSortBy": {"predicate": "chapter", "reverse": False}}
    for page in range(1, 1001):
        j = get_json(session, f"{LMS}/api/course/{course}/coursewares",
                     params={"page": page, "page_size": 20, "conditions": json.dumps(conditions)})
        rows.extend(j["activities"])
        if page >= int(j["pages"]):
            break
    require(len(rows) == int(j["total"]) == len({x["id"] for x in rows}) > 0,
            "清单为空、缺页或重复，未提交")
    require(all(str(x["course_id"]) == course and x["type"] == "lesson"
                and str(x["id"]).isdigit() for x in rows), "收到非本课程录播")
    return sorted(rows, key=lambda x: (x["data"]["lesson_start"], x["id"]))


def checked(url, host):
    u = urlsplit(url)
    require(u.scheme == "https" and u.netloc in ({host, host + ":8805"} if host == "v-ispace.xjtu.edu.cn" else {host}), "非预期的媒体或结果地址，已停止")
    return url


def media(session, x, camera):
    j = get_json(session, f"{LMS}/api/activities/{x['id']}")
    require(j["lesson_resource"]["id"] == x["data"]["lesson_resource_id"], "课次资源不匹配")
    track = next((v for v in j["video_suite"]["videos"] if v["camera_type"] == camera), None)
    require(track, "没有所选机位，请用 tracks 核对")
    url = checked(track["file_url"], "v-ispace.xjtu.edu.cn")
    # Do not forward the LMS cookies to storage or to the speech service.
    with session.get(url, stream=True, headers={"Range": "bytes=0-31"},
                     allow_redirects=False, timeout=TIMEOUT) as r:
        require(r.status_code in (301, 302, 303, 307, 308), "未取得临时媒体链接")
        signed = checked(r.headers["Location"], "s3-ispace.xjtu.edu.cn")
    with requests.get(signed, stream=True, headers={"Range": "bytes=0-31"},
                      allow_redirects=False, timeout=TIMEOUT) as r:
        require(r.status_code in (200, 206) and b"ftyp" in next(r.iter_content(32), b""),
                "临时地址无法直接读取 MP4，未发送给百炼")
    return signed


def config(path):
    data = {}
    if path:
        with path.open(encoding="utf-8-sig", newline="") as fp:
            data = dict(row for row in csv.reader(fp) if len(row) == 2)
    ws = data.get("workspaceId") or os.getenv("DASHSCOPE_WORKSPACE_ID", "")
    key = data.get("apiKey") or os.getenv("DASHSCOPE_API_KEY", "")
    require(re.fullmatch("[a-zA-Z0-9-]+", ws) and key.strip(), "请配置北京地域百炼工作空间与密钥")
    api = f"https://{ws}.cn-beijing.maas.aliyuncs.com/api/v1"
    require(data.get("dashScope", api).rstrip("/") == api, "CSV 服务地址与北京工作空间不符")
    return api, {"Authorization": "Bearer " + key.strip()}


def render(result):
    track = result["transcripts"][0]
    lines, last = [], -60000
    for item in track.get("sentences", []):
        ms = int(item["begin_time"])
        if ms - last >= 60000:
            last = ms
            lines.append(f"[{ms//60000:02d}:{ms//1000%60:02d}] ")
        lines[-1] += item["text"]
    text = "\n\n".join(lines) or track.get("text", "")
    require(re.search(r"\w", re.sub(r"\[\d+:\d+\]", "", text)), "未识别到正文，请核对机位")
    return text.strip()


def transcribe(session, x, camera, api, headers, task):
    if not task.exists():
        link = media(session, x, camera)
        # Exclusive marker BEFORE submission. A lost response is not safe to retry.
        with task.open("x", encoding="ascii") as fp:
            fp.write("PENDING")
        response = requests.post(api + "/services/audio/asr/transcription",
                                 headers={**headers, "X-DashScope-Async": "enable"},
                                 json={"model": MODEL, "input": {"file_urls": [link]},
                                       "parameters": {"channel_id": [0], "language_hints": ["zh", "en"]}},
                                 timeout=TIMEOUT, allow_redirects=False)
        if response.status_code in (400, 401, 402, 403, 429):
            task.unlink()
            code = response.json().get("code", "")
            reason = "免费额度受限" if code == "AllocationQuota.FreeTierOnly" else "检查权限、余额或限流"
            raise ValueError(f"百炼拒绝请求 HTTP {response.status_code}：{reason}")
        require(response.status_code == 200, "提交结果不明，请先在百炼核对任务")
        tid = response.json()["output"]["task_id"]
        require(re.fullmatch("[a-zA-Z0-9_-]+", tid), "任务回执异常")
        task.write_text(tid, encoding="ascii")
    tid = task.read_text("ascii").strip()
    require(tid != "PENDING" and re.fullmatch("[a-zA-Z0-9_-]+", tid),
            "上次提交结果不明，先对账，不自动重投")
    for _ in range(180):
        info = get_json(requests, api + "/tasks/" + tid, headers=headers)["output"]
        status = info["task_status"]
        if status == "SUCCEEDED":
            result = info["results"][0]
            require("transcription_url" in result, "单文件识别失败，请检查百炼任务详情")
            link = result["transcription_url"]
            require(re.fullmatch(r"[a-zA-Z0-9.-]+\.oss-cn-beijing\.aliyuncs\.com",
                                 urlsplit(link).netloc) and link.startswith("https://"),
                    "非预期的结果域名，未下载")
            return render(get_json(requests, link))
        require(status in ("PENDING", "RUNNING"), "云端任务失败或过期，请核对任务回执")
        time.sleep(10)
    raise ValueError("云端仍在处理，保留任务号，稍后用相同参数续跑")


def target(root, i, x):
    title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", x["title"]).strip(" .")[:96]
    return root / f"{i:03d} {title} [{x['id']}].txt"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["list", "tracks", "run"])
    p.add_argument("--har", type=Path, required=True)
    p.add_argument("--cookie", type=Path, required=True)
    p.add_argument("--course")
    p.add_argument("--camera", default="INSTRUCTOR")
    p.add_argument("--keys", type=Path)
    p.add_argument("--out", type=Path)
    p.add_argument("--start", type=int, default=1)
    p.add_argument("--end", type=int)
    args = p.parse_args()
    course = discover(args.har, args.course)
    s = school(args.cookie, course)
    rows = catalog(s, course)
    end = args.end if args.end is not None else len(rows)
    require(1 <= args.start <= end <= len(rows), "课次范围错误")
    print(f"课程 {course}，共 {len(rows)} 节")
    if args.action == "run":
        require(args.out, "run 需要 --out")
        api, auth = config(args.keys)
        root = args.out / course
        root.mkdir(parents=True, exist_ok=True)
    for i in range(args.start, end + 1):
        x = rows[i-1]
        print(i, x["title"], flush=True)
        if args.action == "tracks":
            j = get_json(s, f"{LMS}/api/activities/{x['id']}")
            print([v["camera_type"] for v in j["video_suite"]["videos"]])
        if args.action != "run":
            continue
        dest = target(root, i, x)
        task = root / f".{x['id']}.task"
        old = list(root.glob(f"* [[]{x['id']}].txt"))
        if old:
            require(len(old) == 1 and not old[0].is_symlink() and
                    old[0].read_text("utf-8-sig").partition("\n")[2].strip(), "本地结果重复或为空，请核对")
            print("已存在，跳过")
            continue
        text = transcribe(s, x, args.camera, api, auth, task)
        tmp = dest.with_suffix(".partial")
        with tmp.open("x", encoding="utf-8-sig") as fp:
            fp.write(x["title"] + "\n\n" + text + "\n")
        require(not dest.exists(), "目标已存在")
        tmp.rename(dest)
        task.unlink()
        print(len(text), "字符", "请检查过短文本和机位" if len(text) < 500 else "", flush=True)


if __name__ == "__main__":
    try:
        main()
    except ValueError as exc:
        sys.exit(str(exc) if type(exc) is ValueError else "响应或文件格式异常")
    except Exception as exc:
        sys.exit(type(exc).__name__ + "：操作中断，检查网络、文件和登录，保留已有回执")
