"""Read recent images from one Redis list, optionally import into a standard dataset.
Python: run(host, prefix, question, number=10, root=Path(...))
CLI: python redis_images.py --host localhost --prefix demo: --question example
Without --root, only read and report counts. With --root, write new files in category/question/version.
Source: VisPraxis apps/api/app/redis_images.py. Credentials come from VISPRAXIS_REDIS_USERNAME and VISPRAXIS_REDIS_PASSWORD.
"""
import argparse
import base64
import hashlib
import json
import os
import re
from pathlib import Path

import redis


def _image(value: bytes, field: str) -> tuple[str, bytes] | None:
    try:
        if field:
            value = json.loads(value)[field].encode()
        if value.startswith(b"data:image/"):
            value = value.split(b";base64,", 1)[1]
        if not value.startswith((b"\x89PNG", b"\xff\xd8", b"RIFF")):
            value = base64.b64decode(value, validate=True)
    except (ValueError, TypeError, KeyError, IndexError, AttributeError):
        return None
    if value.startswith(b"\x89PNG\r\n\x1a\n"):
        kind = "png"
    elif value.startswith(b"\xff\xd8\xff"):
        kind = "jpeg"
    elif value.startswith(b"RIFF") and value[8:12] == b"WEBP":
        kind = "webp"
    else:
        return None
    return kind, value


def _component(value: str) -> str:
    if (not re.fullmatch(r"[\w.-]{1,160}", value) or value.endswith(".")
            or value.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL"}
            or re.fullmatch(r"(COM|LPT)[0-9]", value.split(".")[0].upper())):
        raise ValueError("无效的标准目录名称，请检查大类、题型和版本")
    return value


def _save(root: Path, category: str, question: str, version: str, images: list) -> dict:
    root = root.expanduser().resolve()
    directory = root / _component(category) / _component(question) / _component(version)
    if directory.resolve() != directory:
        raise ValueError("标准目录包含重定向路径")
    files = []
    created = 0
    if images:
        directory.mkdir(parents=True, exist_ok=True)
    for kind, content in images:
        path = directory / f"{hashlib.sha256(content).hexdigest()}.{kind}"
        try:
            with path.open("xb") as output:
                output.write(content)
            created += 1
        except FileExistsError:
            if path.is_symlink() or not path.is_file() or path.read_bytes() != content:
                raise ValueError("目标文件冲突，已停止写入")
        files.append(str(path))
    return {"directory": str(directory), "files": files, "created": created, "duplicates": len(files) - created}


def run(host: str, prefix: str, question: str, *, number: int = 10, port: int = 6379, db: int = 0,
        tls: bool = False, username: str | None = None, password: str | None = None,
        newest_first: bool = True, image_field: str = "", root: Path | None = None,
        category: str = "redis", version: str = "latest") -> dict:
    if not 1 <= number <= 30:
        raise ValueError("张数应为 1 到 30")
    if not prefix or any(char in prefix for char in "*?[]{}"):
        raise ValueError("请输入有效的 Key 前缀")
    if question:
        _component(question)
    if root is not None and not question:
        raise ValueError("保存到标准目录需要指定 question")
    with redis.Redis(host=host, port=port, db=db, ssl=tls, username=username, password=password,
                     socket_connect_timeout=3, socket_timeout=4) as client:
        if newest_first:
            rows = client.lrange(prefix + question, 0, number - 1)
        else:
            rows = client.lrange(prefix + question, -number, -1)
            rows.reverse()
    if sum(map(len, rows)) > 20 * 1024 * 1024:
        raise ValueError("本次读取超过 20 MB，请减少张数")
    images = [image for row in rows if (image := _image(row, image_field))]
    result = {"count": len(images), "skipped": len(rows) - len(images)}
    if root is not None:
        return {**result, **_save(root, category, question, version, images)}
    result["images"] = [f"data:image/{kind};base64,{base64.b64encode(value).decode()}" for kind, value in images]
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", type=int, default=6379)
    parser.add_argument("--db", type=int, default=0)
    parser.add_argument("--tls", action="store_true")
    parser.add_argument("--prefix", required=True)
    parser.add_argument("--question", required=True)
    parser.add_argument("--number", type=int, default=10)
    parser.add_argument("--newest-last", action="store_true")
    parser.add_argument("--image-field", default="")
    parser.add_argument("--root", type=Path)
    parser.add_argument("--category", default="redis")
    parser.add_argument("--version", default="latest")
    args = vars(parser.parse_args(argv))
    args["newest_first"] = not args.pop("newest_last")
    try:
        result = run(**args, username=os.getenv("VISPRAXIS_REDIS_USERNAME"), password=os.getenv("VISPRAXIS_REDIS_PASSWORD"))
    except (ValueError, redis.RedisError, OSError) as error:
        parser.error(str(error) if isinstance(error, ValueError) else "Redis 读取或文件写入失败，请检查连接和权限")
    result.pop("images", None)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
