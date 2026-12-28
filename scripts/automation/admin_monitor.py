"""Read an admin monitoring endpoint as JSON, without writing files.
Python: run(base_url, query, api_key=..., at=...)
CLI: python admin_monitor.py --url http://localhost:8080/api/v1 --query health
Source: VisPraxis apps/api/app/monitor_service.py. Non-health queries use VISPRAXIS_ADMIN_API_KEY.
"""
import argparse
import ipaddress
import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timezone
from urllib.parse import quote, urlencode, urlsplit

ENDPOINTS = {
    "health": "health", "tasks": "tasks", "hourly_report": "reports/hourly_report",
    "night_report": "reports/night_report", "daily_report": "reports/daily_report",
}
PURPOSES = {
    "health": "检查服务是否正常",
    "tasks": "查看任务列表、下次运行时间和上次是否出错",
    "hourly_report": "查询小时调用量",
    "night_report": "查询夜间调用量",
    "daily_report": "查询每日调用量",
}
REPORT_TIME = "at 可选，格式 YYYY-MM-DD HH:mm，留空查最近一个时段"
REPORT_TIMEOUT_SECONDS = 30


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request_json(url: str, headers: dict, limit: int = 65536, *, timeout: int = 4) -> object:
    request = urllib.request.Request(url, headers=headers, method="GET")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(limit + 1)
    except urllib.error.HTTPError as error:
        if error.code in (401, 403):
            raise ValueError(f"监控服务拒绝访问（HTTP {error.code}），请检查凭据和权限") from None
        raise ValueError(f"监控服务返回 HTTP {error.code}") from None
    except TimeoutError:
        raise ValueError(f"监控服务响应超时（{timeout} 秒）") from None
    except urllib.error.URLError as error:
        if isinstance(error.reason, TimeoutError):
            raise ValueError(f"监控服务连接超时（{timeout} 秒）") from None
        raise ValueError("监控服务连接失败，请检查地址、证书和网络") from None
    except (OSError, ValueError, UnicodeError):
        raise ValueError("监控服务连接失败，请检查地址、证书和网络") from None
    if len(raw) > limit:
        raise ValueError(f"监控响应超过 {limit // 1024} KiB")
    try:
        return json.loads(raw)
    except (ValueError, RecursionError):
        raise ValueError("监控服务需要返回 JSON") from None


def run(base_url: str, query: str, *, api_key: str = "", at: str | None = None) -> dict:
    parsed = urlsplit(base_url)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment or not parsed.path.rstrip("/").endswith("/api/v1")):
        raise ValueError("请填写以 /api/v1 结尾的服务地址")
    if parsed.scheme == "http" and parsed.hostname != "localhost":
        address = ipaddress.ip_address(parsed.hostname)
        if not (address.is_loopback or address.is_private) or address.is_link_local or address.is_unspecified:
            raise ValueError("HTTP 仅支持本机或内网 IP")
    if query not in ENDPOINTS:
        raise ValueError("请选择要查询的监控接口")
    url = base_url.rstrip("/") + "/" + ENDPOINTS[query]
    if at:
        if not query.endswith("_report"):
            raise ValueError("仅报表支持指定时间")
        try:
            at = datetime.strptime(at, "%Y-%m-%d %H:%M").strftime("%Y-%m-%d %H:%M")
        except ValueError:
            raise ValueError("时间格式应为 YYYY-MM-DD HH:mm") from None
        url += "?" + urlencode({"at": at}, quote_via=quote)
    headers = {"Accept": "application/json"}
    if query != "health":
        if not api_key:
            raise ValueError("请配置 API Key")
        headers["X-API-Key"] = api_key
    timeout = REPORT_TIMEOUT_SECONDS if query.endswith("_report") else 4
    data = request_json(url, headers, 262144, timeout=timeout)
    if query != "health" and headers["X-API-Key"] in json.dumps(data, ensure_ascii=False):
        raise ValueError("监控响应包含凭据，已阻止返回")
    return {"field": query, "data": data, "at": at,
            "observed_at": datetime.now(timezone.utc).isoformat()}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--query", choices=ENDPOINTS, required=True)
    parser.add_argument("--at")
    args = parser.parse_args(argv)
    try:
        data = run(args.url, args.query, api_key=os.getenv("VISPRAXIS_ADMIN_API_KEY", ""), at=args.at)
    except ValueError as error:
        parser.error(str(error))
    print(json.dumps(data, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
