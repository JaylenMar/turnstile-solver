"""最小 Turnstile 侧车。

相对上游 gauravsuman007/camoufox-turnstile-solver 的三处修正：
  1. /solve 接受 cookies（上游没有这个入参，导致无法进入需要登录/验证态的下载页）
  2. agree_click 之后等待真实跳转，未跳转则重试（上游只点一次就往下走）
  3. 等 widget 容器高度 > 40 再点击（上游固定等 5 秒；实测容器初始高度为 0，
     此时按 h/2 计算落点会点在 widget 顶边上）

只保留 /healthz 与 /solve，不含上游的 tuta 端点。
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s")
log = logging.getLogger("turnstile-solver")

app = FastAPI(title="Turnstile Solver (patched)", version="1.1.0")

# 一个请求一台 Firefox；并发只会在单容器里互相拖慢。
_solver_lock = asyncio.Lock()


class PrePost(BaseModel):
    """在导航到 url 之前先发一个表单 POST（保留上游能力）。"""
    url: str
    data: str


class Cookie(BaseModel):
    """浏览器要注入的 Cookie。domain 留空时按目标站点主机名补全。"""
    name: str
    value: str
    domain: str = ""
    path: str = "/"


class SolveRequest(BaseModel):
    url: str = Field(..., description="渲染 widget 的页面")
    pre_post: PrePost | None = None
    agree_click: str | None = Field(default=None, description="加载后要点击的 CSS 选择器")
    widget_selector: str = Field(default=".cf-turnstile")
    post_click_wait: int = Field(default=6000, ge=0, le=30000,
                                 description="agree_click 后等待跳转的毫秒数")
    max_timeout: int = Field(default=90, ge=10, le=180)
    cookies: list[Cookie] | None = Field(default=None, description="注入浏览器的 Cookie")
    user_agent: str | None = None


class SolveResponse(BaseModel):
    ok: bool
    token: str = ""
    cookies: list[dict[str, Any]] = []
    html: str = ""
    elapsed: float = 0.0
    error: str = ""
    steps: list[str] = []


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


def _host(url: str) -> str:
    from urllib.parse import urlparse
    return urlparse(url).hostname or ""


async def _click_widget(page, selector: str) -> bool:
    """等 widget 真正完成布局（高度 > 40）后再点击，落点 x+30 / 垂直中点。"""
    for _ in range(40):                       # 最多约 20 秒
        rect = await page.evaluate(
            f"""() => {{
                const d = document.querySelector({selector!r});
                if (!d) return null;
                const r = d.getBoundingClientRect();
                return {{x: r.x, y: r.y, w: r.width, h: r.height}};
            }}"""
        )
        if rect and rect["w"] > 0 and rect["h"] > 40:
            x = rect["x"] + 30 + random.uniform(-2, 2)
            y = rect["y"] + rect["h"] / 2 + random.uniform(-2, 2)
            await page.mouse.move(x - 60, y - 20, steps=10)
            await page.mouse.move(x, y, steps=6)
            await page.mouse.click(x, y, delay=120)
            return True
        await page.wait_for_timeout(500)
    return False


@app.post("/solve", response_model=SolveResponse)
async def solve(req: SolveRequest) -> SolveResponse:
    from camoufox.async_api import AsyncCamoufox

    t0 = time.monotonic()
    steps: list[str] = []

    async with _solver_lock:
        try:
            async with AsyncCamoufox(
                headless="virtual",
                geoip=False,
                humanize=True,
                exclude_addons=["UBO"],   # UBO 会拦 challenges.cloudflare.com
            ) as b:
                page = await b.new_page()

                if req.user_agent:
                    await page.set_extra_http_headers({"User-Agent": req.user_agent})

                # 1) 注入 Cookie（上游没有这一步）
                if req.cookies:
                    host = _host(req.url)
                    jar = []
                    for c in req.cookies:
                        domain = c.domain or host
                        jar.append({"name": c.name, "value": c.value,
                                    "domain": domain, "path": c.path or "/"})
                    await page.context.add_cookies(jar)
                    steps.append(f"注入 Cookie {len(jar)} 项")

                # 2) 可选的前置表单 POST
                if req.pre_post is not None:
                    from urllib.parse import parse_qsl
                    await page.request.post(
                        req.pre_post.url,
                        form=dict(parse_qsl(req.pre_post.data, keep_blank_values=True)),
                        headers={"Content-Type": "application/x-www-form-urlencoded"},
                    )
                    steps.append("前置 POST 完成")

                # 3) 打开页面
                await page.goto(req.url, wait_until="load", timeout=req.max_timeout * 1000)
                steps.append(f"已加载 {page.url[:80]}")

                # 4) agree_click：等新标签页或真实跳转，没到就重试
                # 目标页的「下载」按钮常用 window.open 打开新页，原页面 URL 不变；
                # 只盯当前页会永远看不到 widget。
                if req.agree_click:
                    before_url = page.url
                    before_tabs = len(page.context.pages)
                    for attempt in range(1, 4):
                        try:
                            await page.click(req.agree_click, timeout=10_000)
                            steps.append(f"第 {attempt} 次点击 {req.agree_click}")
                        except Exception as e:                        # noqa: BLE001
                            steps.append(f"第 {attempt} 次点击失败: {str(e)[:80]}")

                        deadline = time.monotonic() + req.post_click_wait / 1000
                        landed = None
                        while time.monotonic() < deadline:
                            tabs = page.context.pages
                            if len(tabs) > before_tabs:
                                landed = tabs[-1]          # 新标签页
                                break
                            if page.url != before_url:
                                landed = page              # 原地跳转
                                break
                            await page.wait_for_timeout(300)

                        if landed is not None:
                            if landed is not page:
                                try:
                                    await landed.wait_for_load_state("load", timeout=20_000)
                                except Exception:          # noqa: BLE001
                                    pass
                            page = landed
                            steps.append(f"已进入下载页 {page.url[:80]}")
                            break
                        if attempt == 3:
                            steps.append("点击后既无新标签页也无跳转")

                # 5) 点 widget 取 token
                clicked = await _click_widget(page, req.widget_selector)
                steps.append("已点击 widget" if clicked else "未找到可点击的 widget")

                deadline = time.monotonic() + req.max_timeout
                token = ""
                while time.monotonic() < deadline:
                    token = await page.evaluate(
                        "document.querySelector('input[name=\"cf-turnstile-response\"]')?.value || ''"
                    )
                    if token:
                        break
                    await page.wait_for_timeout(500)

                html = await page.content()
                cookies = await page.context.cookies()
                elapsed = time.monotonic() - t0
                if token:
                    steps.append(f"拿到 token（{len(token)} 字符）")
                    log.info("solved in %.1fs", elapsed)
                    return SolveResponse(ok=True, token=token, cookies=cookies,
                                         html=html, elapsed=elapsed, steps=steps)
                steps.append("超时仍无 token")
                log.warning("widget never populated after %.1fs", elapsed)
                return SolveResponse(ok=False, cookies=cookies, html=html, elapsed=elapsed,
                                     error="Turnstile widget never populated", steps=steps)
        except Exception as e:                                        # noqa: BLE001
            log.exception("solve failed")
            raise HTTPException(status_code=500,
                                detail=f"{type(e).__name__}: {e}") from e
