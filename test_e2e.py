#!/usr/bin/env python3
"""구독 영수증 정리 v0.1.0 — E2E 검증 (Playwright)

실행:
    python3 test_e2e.py

산출물:
    test-results.json
    test-results.md
    test-artifacts/  (다운로드된 CSV·JSON)
    e2e-shots/*.png  (환경변수 SUB_RECEIPT_SHOTS_DIR로 변경 가능)
"""
from __future__ import annotations

import calendar
import json
import os
import pathlib
import sys
import traceback
from datetime import date, datetime, timedelta

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE
HTML_PATH = HERE / "index.html"
HTML_URI = HTML_PATH.resolve().as_uri()
SHOTS_DIR = pathlib.Path(os.environ.get("SUB_RECEIPT_SHOTS_DIR", str(HERE / "e2e-shots")))
ART_DIR = HERE / "test-artifacts"

# 이 실행 환경에는 Chromium 런타임 라이브러리가 따로 풀려 있다. 일반 PC에는 없어도 된다.
_LOCAL_LIBS = next((d for d in (HERE / ".browser-libs", HERE.parent / ".browser-libs", HERE.parent.parent / ".browser-libs") if d.exists()), None)
if _LOCAL_LIBS is not None:
    _lib_paths = [
        str(_LOCAL_LIBS / "usr" / "lib" / "x86_64-linux-gnu"),
        str(_LOCAL_LIBS / "lib" / "x86_64-linux-gnu"),
    ]
    _cur = os.environ.get("LD_LIBRARY_PATH", "")
    os.environ["LD_LIBRARY_PATH"] = ":".join(_lib_paths + ([_cur] if _cur else []))

from playwright.sync_api import sync_playwright  # noqa: E402

SHOTS_DIR.mkdir(parents=True, exist_ok=True)
ART_DIR.mkdir(parents=True, exist_ok=True)

results: list[dict] = []
console_errors: list[str] = []
page_errors: list[str] = []
external_requests: list[str] = []
screenshots: dict[str, str] = {}


def check(name: str, ok: bool, detail: str = "") -> bool:
    ok = bool(ok)
    results.append({"name": name, "pass": ok, "detail": str(detail)})
    print(("  PASS  " if ok else "  FAIL  ") + name + (f" — {detail}" if detail else ""))
    return ok


def attach(page, label: str):
    page.on("pageerror", lambda exc: page_errors.append(f"[{label}] {exc}"))
    page.on("console", lambda m: console_errors.append(f"[{label}] {m.text}") if m.type == "error" else None)

    def on_req(req):
        url = req.url
        if url.startswith(("file:", "data:", "blob:", "about:")):
            return
        external_requests.append(f"[{label}] {url}")

    page.on("request", on_req)


def shot(page, name: str, full: bool = False) -> str:
    path = SHOTS_DIR / name
    page.screenshot(path=str(path), full_page=full)
    screenshots[name] = str(path)
    return str(path)


def wait_toast_gone(page):
    try:
        page.wait_for_function("() => !document.querySelector('#toast').classList.contains('is-on')", timeout=6000)
    except Exception:  # noqa: BLE001
        pass
    page.wait_for_timeout(120)


def summary(page) -> dict:
    return page.evaluate(
        """() => {
          const t = s => (document.querySelector(s)?.textContent || '').trim();
          return {
            date: t('#sum-date'), monthly: t('#sum-monthly'), annual: t('#sum-annual'),
            annualExact: t('#sum-annual-exact'), nextDate: t('#sum-next-date'), nextDetail: t('#sum-next-detail'),
            saving: t('#sum-saving'), savingDetail: t('#sum-saving-detail'), counts: t('#sum-counts'),
            note: t('#sum-note'), listCount: t('#list-count'), rows: document.querySelectorAll('#list .sub-row').length,
            checkRows: document.querySelectorAll('#checklist .check-row').length,
            toast: t('#toast'), toastOn: document.querySelector('#toast')?.classList.contains('is-on') || false,
            skipped: t('#skipped-note'), skippedHidden: document.querySelector('#skipped-note')?.hidden ?? true,
            empty: !!document.querySelector('#list .list-empty'), checkEmpty: !!document.querySelector('#checklist .check-empty'),
            names: Array.from(document.querySelectorAll('#list .sub-name')).map(e => e.textContent.trim()),
          };
        }"""
    )


def row_status(page, key: str) -> str:
    return page.evaluate(
        """(k) => { const r = Array.from(document.querySelectorAll('#list .sub-row')).find(x => x.getAttribute('data-key') === k); return r ? r.getAttribute('data-status') : null; }""",
        key,
    )


def row_text(page, key: str) -> str:
    return page.evaluate(
        """(k) => { const r = Array.from(document.querySelectorAll('#list .sub-row')).find(x => x.getAttribute('data-key') === k); return r ? r.innerText : ''; }""",
        key,
    )


def set_status(page, key: str, status: str):
    page.evaluate(
        """([k, st]) => { const r = Array.from(document.querySelectorAll('#list .sub-row')).find(x => x.getAttribute('data-key') === k); r.querySelector(`.seg-btn[data-status="${st}"]`).click(); }""",
        [key, status],
    )


def next_due(last: date, today: date) -> date:
    for k in range(1, 25):
        y = last.year + (last.month - 1 + k) // 12
        m = (last.month - 1 + k) % 12 + 1
        d = min(last.day, calendar.monthrange(y, m)[1])
        cand = date(y, m, d)
        if cand > today:
            return cand
    raise RuntimeError("next_due out of range")


def dday_label(days: int) -> str:
    return "오늘 결제" if days == 0 else f"D-{days}"


TODAY = date(2026, 12, 30)  # v2: 날짜 의존 테스트를 고정 날짜로 (page.clock.install과 함께)
FIXED_NOW = "2026-12-30T12:00:00+09:00"
# 샘플 12건의 최근 결제일 (월별 결제일)
SAMPLE_LAST = {
    "netflix": date(2026, 12, 3), "youtube": date(2026, 12, 5), "spotify": date(2026, 12, 1),
    "icloud": date(2026, 12, 2), "coupangwow": date(2026, 12, 8), "naverplus": date(2026, 12, 10),
    "baeminclub": date(2026, 12, 11), "chatgpt": date(2026, 12, 4), "claude": date(2026, 12, 6),
    "notion": date(2026, 12, 7), "m:초록마을": date(2026, 12, 9),
}
SAMPLE_AMOUNTS = {
    "netflix": 17000, "youtube": 14900, "spotify": 10900, "icloud": 3300, "coupangwow": 7890,
    "naverplus": 4900, "baeminclub": 3900, "chatgpt": 29000, "claude": 29000, "notion": 14000,
    "m:초록마을": 25000,
}
SAMPLE_NAMES = {
    "넷플릭스", "유튜브 프리미엄", "스포티파이", "iCloud+", "쿠팡와우", "네이버플러스 멤버십",
    "배민클럽", "ChatGPT Plus", "Claude Pro", "Notion", "초록마을",
}
MONTHLY_ALL = sum(SAMPLE_AMOUNTS.values())  # 159,790
ANNUAL_ALL = MONTHLY_ALL * 12  # 1,917,480


def fmt(n: int) -> str:
    return f"{n:,}원"


def expected_next(excluded: set[str]) -> tuple[str, str]:
    cands = []
    for k, last in SAMPLE_LAST.items():
        if k in excluded:
            continue
        nd = next_due(last, TODAY)
        cands.append((nd, k))
    nd, k = min(cands)
    days = (nd - TODAY).days
    name = {
        "netflix": "넷플릭스", "youtube": "유튜브 프리미엄", "spotify": "스포티파이", "icloud": "iCloud+",
        "coupangwow": "쿠팡와우", "naverplus": "네이버플러스 멤버십", "baeminclub": "배민클럽",
        "chatgpt": "ChatGPT Plus", "claude": "Claude Pro", "notion": "Notion", "m:초록마을": "초록마을",
    }[k]
    return f"{nd.month}월 {nd.day}일 ({dday_label(days)})", f"{name} · {fmt(SAMPLE_AMOUNTS[k])}"


def main() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch()

        # ════════════════════════════════════════════════════════════
        # A. 데스크톱 1440×900 — 메인 플로우
        # ════════════════════════════════════════════════════════════
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        ctx.grant_permissions(["clipboard-read", "clipboard-write"])
        page = ctx.new_page()
        attach(page, "desktop")
        page.clock.install(time=FIXED_NOW)
        page.goto(HTML_URI)
        page.wait_for_load_state("load")

        check("A01 파일 로드 · 제목", "구독 영수증 정리" in page.title(), page.title())
        pill = page.locator("#privacy-pill").inner_text()
        check("A02 로컬 안내 문구 '이 기기 밖으로 절대 나가지 않아요'", "이 기기 밖으로 절대 나가지 않아요" in pill, pill.replace("\n", " "))
        s = summary(page)
        check("A03 첫 진입 — 빈 상태", s["empty"] and s["rows"] == 0 and s["monthly"] == "0원" and s["listCount"] == "0개", f"rows={s['rows']} monthly={s['monthly']}")
        check("A04 첫 진입 — 해지 체크리스트 빈 상태", s["checkEmpty"] and s["checkRows"] == 0)
        shot(page, "01-desktop-empty-1440x900.png")

        # ── 샘플 12건 불러오기
        page.click("#btn-sample")
        page.wait_for_timeout(250)
        s = summary(page)
        check("A05 샘플 12건 → 구독 11개 인식", s["rows"] == 11 and s["listCount"] == "11개", f"rows={s['rows']} listCount={s['listCount']}")
        check("A06 인식된 구독 이름 11종 일치", set(s["names"]) == SAMPLE_NAMES, ", ".join(sorted(s["names"])))
        check("A07 월 고정 구독료 합계 = 159,790원", s["monthly"] == fmt(MONTHLY_ALL), s["monthly"])
        check("A08 연 환산 문구 '1년이면 약 192만 원!'", s["annual"] == "1년이면 약 192만 원!", s["annual"])
        check("A09 연 환산 정확액 1,917,480원", f"{ANNUAL_ALL:,}원" in s["annualExact"], s["annualExact"])
        exp_next_date, exp_next_detail = expected_next(set())
        check("A10 다음 결제 예정일 = 스포티파이 (샘플 최단)", s["nextDate"] == exp_next_date and s["nextDetail"] == exp_next_detail, f"{s['nextDate']} / {s['nextDetail']}")
        check("A11 첫 상태 — 해지 시 1년 절약액 0원", s["saving"] == "0원", s["saving"])
        check("A12 첫 상태 — 구독 현황 '유지 11 · 해지 고민 0 · 해지 예정 0'", s["counts"] == "유지 11 · 해지 고민 0 · 해지 예정 0", s["counts"])
        check("A13 샘플 토스트 표시", s["toastOn"] and "샘플 문자 12건" in s["toast"], s["toast"])

        t_netflix = row_text(page, "netflix")
        check("A14 넷플릭스 행 — 금액 17,000원 · 구독 키워드 · 영상", "17,000원" in t_netflix and "구독 키워드" in t_netflix and "영상" in t_netflix, t_netflix.replace("\n", " | "))
        t_veg = row_text(page, "m:초록마을")
        check("A15 초록마을 행 — 같은 가맹점 반복(2회) 인식", "25,000원" in t_veg and "같은 가맹점 반복" in t_veg and "2회 결제" in t_veg, t_veg.replace("\n", " | "))
        t_yt = row_text(page, "youtube")
        check("A16 유튜브 프리미엄 행 — YouTube 영문 별칭 인식", "유튜브 프리미엄" in t_yt and "14,900원" in t_yt)
        t_ic = row_text(page, "icloud")
        check("A17 iCloud+ 행 — Apple iCloud+ 인식", "iCloud+" in t_ic and "3,300원" in t_ic)
        wait_toast_gone(page)
        page.evaluate("window.scrollTo(0, 0)")
        page.wait_for_timeout(150)
        shot(page, "02-desktop-loaded-1440x900.png")
        shot(page, "03-desktop-loaded-full-1440.png", full=True)

        # ── 같은 샘플 다시 불러오기 — 중복 없이 업데이트
        page.click("#btn-sample")
        page.wait_for_timeout(200)
        s = summary(page)
        check("A18 샘플 재실행 — 중복 없이 11개 유지", s["rows"] == 11 and s["monthly"] == fmt(MONTHLY_ALL) and "업데이트" in s["toast"], f"rows={s['rows']} toast={s['toast']}")

        # ── 상태 토글 ① 넷플릭스 → 해지 예정
        set_status(page, "netflix", "해지 예정")
        page.wait_for_timeout(150)
        s = summary(page)
        check("A19 넷플릭스 해지 예정 → 월 142,790원 (17,000원 제외)", s["monthly"] == fmt(MONTHLY_ALL - 17000), s["monthly"])
        check("A20 해지 시 1년 절약액 = 17,000×12 = 204,000원", s["saving"] == fmt(17000 * 12) and "1개 기준" in s["savingDetail"], f"{s['saving']} / {s['savingDetail']}")
        check("A21 연 환산 갱신 — 1,713,480원 · 약 171만 원", f"{1713480:,}원" in s["annualExact"] and s["annual"] == "1년이면 약 171만 원!", f"{s['annual']} / {s['annualExact']}")
        check("A22 현황 '유지 10 · 해지 고민 0 · 해지 예정 1' · 체크리스트 1건", s["counts"] == "유지 10 · 해지 고민 0 · 해지 예정 1" and s["checkRows"] == 1, f"{s['counts']} / check={s['checkRows']}")
        check("A23 해지 예정 행 상태 표시", row_status(page, "netflix") == "해지 예정")
        check("A24 다음 결제 예정일은 그대로 스포티파이", s["nextDate"] == exp_next_date and s["nextDetail"] == exp_next_detail, f"{s['nextDate']} / {s['nextDetail']}")

        # ── 상태 토글 ② ChatGPT Plus → 해지 고민
        set_status(page, "chatgpt", "해지 고민")
        page.wait_for_timeout(150)
        s = summary(page)
        check("A25 해지 고민은 월 구독료에 포함 (142,790원 유지)", s["monthly"] == fmt(MONTHLY_ALL - 17000), s["monthly"])
        check("A26 절약액 = (17,000+29,000)×12 = 552,000원", s["saving"] == fmt(46000 * 12) and "2개 기준" in s["savingDetail"], f"{s['saving']} / {s['savingDetail']}")
        check("A27 현황 '유지 9 · 해지 고민 1 · 해지 예정 1' · 체크리스트 2건", s["counts"] == "유지 9 · 해지 고민 1 · 해지 예정 1" and s["checkRows"] == 2, f"{s['counts']} / check={s['checkRows']}")

        # ── 상태 토글 ③ 스포티파이 → 해지 예정
        set_status(page, "spotify", "해지 예정")
        page.wait_for_timeout(150)
        s = summary(page)
        check("A28 스포티파이 해지 예정 → 월 131,890원", s["monthly"] == fmt(MONTHLY_ALL - 17000 - 10900), s["monthly"])
        check("A29 절약액 = (17,000+29,000+10,900)×12 = 682,800원", s["saving"] == fmt(56900 * 12), s["saving"])
        exp_next2 = expected_next({"netflix", "spotify"})
        check("A30 다음 결제 예정일 → iCloud+로 이동", s["nextDate"] == exp_next2[0] and s["nextDetail"] == exp_next2[1], f"{s['nextDate']} / {s['nextDetail']}")
        check("A31 현황 '유지 8 · 해지 고민 1 · 해지 예정 2' · 체크리스트 3건", s["counts"] == "유지 8 · 해지 고민 1 · 해지 예정 2" and s["checkRows"] == 3, f"{s['counts']} / check={s['checkRows']}")

        # ── 스포티파이 원복 → 유지
        set_status(page, "spotify", "유지")
        page.wait_for_timeout(150)
        s = summary(page)
        check("A32 스포티파이 유지로 원복 → 월 142,790 · 절약 552,000", s["monthly"] == fmt(142790) and s["saving"] == fmt(552000) and s["nextDate"] == exp_next_date and s["checkRows"] == 2, f"{s['monthly']} / {s['saving']} / {s['nextDate']}")
        page.wait_for_timeout(100)
        shot(page, "04-desktop-toggled-full-1440.png", full=True)
        page.locator(".receipt").screenshot(path=str(SHOTS_DIR / "05-desktop-receipt-toggled.png"))
        screenshots["05-desktop-receipt-toggled.png"] = str(SHOTS_DIR / "05-desktop-receipt-toggled.png")
        page.locator("#checklist").screenshot(path=str(SHOTS_DIR / "06-desktop-checklist.png"))
        screenshots["06-desktop-checklist.png"] = str(SHOTS_DIR / "06-desktop-checklist.png")

        # ── reload 유지 (localStorage)
        page.reload()
        page.wait_for_load_state("load")
        page.wait_for_timeout(150)
        s = summary(page)
        check("A33 reload 후 11개 구독 유지", s["rows"] == 11 and s["listCount"] == "11개" and s["monthly"] == fmt(142790), f"rows={s['rows']} monthly={s['monthly']}")
        check("A34 reload 후 상태 유지 (넷플릭스 해지 예정 · ChatGPT 해지 고민)", row_status(page, "netflix") == "해지 예정" and row_status(page, "chatgpt") == "해지 고민", f"{row_status(page, 'netflix')} / {row_status(page, 'chatgpt')}")
        check("A35 reload 후 절약액 552,000원 · 체크리스트 2건 · 연 171만 원", s["saving"] == fmt(552000) and s["checkRows"] == 2 and s["annual"] == "1년이면 약 171만 원!", f"{s['saving']} / {s['annual']}")

        # ── 체크리스트 체크 → reload 유지
        page.locator('#checklist .check-row:has-text("ChatGPT Plus")').click()
        page.wait_for_timeout(120)
        checked = page.locator('#checklist .check-input[data-check="chatgpt"]').is_checked()
        check("A36 체크리스트 체크 동작", checked)
        page.reload()
        page.wait_for_load_state("load")
        page.wait_for_timeout(150)
        checked2 = page.locator('#checklist .check-input[data-check="chatgpt"]').is_checked()
        check("A37 reload 후 체크리스트 체크 유지", checked2)

        # ── 요약 텍스트 복사
        page.click("#btn-copy")
        page.wait_for_timeout(250)
        s = summary(page)
        check("A38 요약 복사 토스트", "복사했어요" in s["toast"], s["toast"])
        clip = None
        try:
            clip = page.evaluate("async () => { try { return await navigator.clipboard.readText(); } catch (e) { return 'ERR:' + e.message; } }")
        except Exception as exc:  # noqa: BLE001
            clip = "ERR:" + str(exc)
        if clip and not str(clip).startswith("ERR:"):
            ok_clip = all(x in clip for x in [
                "구독 영수증 정리", f"월 고정 구독료: {fmt(142790)}", f"1년 환산: {fmt(1713480)}",
                f"해지 시 1년 절약액: {fmt(552000)}", "스포티파이 10,900원", "☑ ChatGPT Plus", "□ 넷플릭스",
            ])
            check("A39 복사된 요약 텍스트 내용 검증", ok_clip, clip.replace("\n", " ⏎ ")[:220])
        else:
            check("A39 복사된 요약 텍스트 내용 검증", False, f"클립보드 읽기 불가: {str(clip)[:120]}")
            check("A39b 클립보드 읽기 예외 기록", True, "헤드리스 파일 출처에서 읽기 권한 없음 — 토스트(A38)로 대체 확인")

        # ── CSV 내보내기
        csv_text = ""
        try:
            with page.expect_download(timeout=8000) as dl_info:
                page.click("#btn-csv")
            dl = dl_info.value
            csv_path = ART_DIR / dl.suggested_filename
            dl.save_as(str(csv_path))
            csv_text = csv_path.read_text(encoding="utf-8-sig")
            lines = [l for l in csv_text.splitlines() if l.strip()]
            check("A40 CSV 다운로드 — 파일명 · 헤더 · 11행", dl.suggested_filename.endswith(".csv") and lines[0] == "가맹점,월 금액(원),최근 결제일,다음 결제일,상태,분류,인식 근거,해지 방법" and len(lines) == 12, f"{dl.suggested_filename} · {len(lines)} lines")
            check("A41 CSV 내용 — 넷플릭스 해지 예정 · 초록마을 반복 인식", "넷플릭스,17000,2026-12-03,,해지 예정,영상,구독 키워드," in csv_text and "초록마을,25000,2026-12-09," in csv_text and "같은 가맹점 2회 반복" in csv_text)
        except Exception as exc:  # noqa: BLE001
            check("A40 CSV 다운로드 — 파일명 · 헤더 · 11행", False, f"{type(exc).__name__}: {exc}")
            check("A41 CSV 내용 — 넷플릭스 해지 예정 · 초록마을 반복 인식", False, "다운로드 실패")

        # ── JSON 내보내기
        try:
            with page.expect_download(timeout=8000) as dl_info:
                page.click("#btn-json")
            dl = dl_info.value
            json_path = ART_DIR / dl.suggested_filename
            dl.save_as(str(json_path))
            data = json.loads(json_path.read_text(encoding="utf-8"))
            sm = data.get("summary", {})
            items = data.get("items", [])
            check("A42 JSON 다운로드 — 11개 · 요약 수치 일치", len(items) == 11 and sm.get("monthly") == 142790 and sm.get("annual") == 1713480 and sm.get("savingAnnual") == 552000, f"items={len(items)} monthly={sm.get('monthly')} saving={sm.get('savingAnnual')}")
            check("A43 JSON — 다음 결제 스포티파이 · counts · 체크 상태", sm.get("nextPayment", {}).get("merchant") == "스포티파이" and sm.get("nextPayment", {}).get("amount") == 10900 and sm.get("counts") == {"keep": 9, "think": 1, "cancel": 1} and sm.get("nextPayment", {}).get("date") == min(next_due(SAMPLE_LAST[k], TODAY) for k in SAMPLE_LAST if k != "netflix").isoformat(), json.dumps(sm, ensure_ascii=False)[:220])
            ni = next(i for i in items if i["name"] == "넷플릭스")
            ci = next(i for i in items if i["name"] == "ChatGPT Plus")
            check("A44 JSON — 넷플릭스 nextDue null · ChatGPT checklistDone true", ni.get("nextDue") is None and ni.get("status") == "해지 예정" and ci.get("checklistDone") is True and ci.get("status") == "해지 고민", f"netflix.nextDue={ni.get('nextDue')} chatgpt.checklistDone={ci.get('checklistDone')}")
        except Exception as exc:  # noqa: BLE001
            check("A42 JSON 다운로드 — 11개 · 요약 수치 일치", False, f"{type(exc).__name__}: {exc}")
            check("A43 JSON — 다음 결제 스포티파이 · counts · 체크 상태", False, "다운로드 실패")
            check("A44 JSON — 넷플릭스 nextDue null · ChatGPT checklistDone true", False, "다운로드 실패")

        # ── 직접 추가 → 삭제
        page.locator("#add-more summary").click()
        page.fill("#add-name", "멜론")
        page.fill("#add-amount", "7,900")
        page.fill("#add-date", "2026-12-15")
        page.click("#btn-add")
        page.wait_for_timeout(200)
        s = summary(page)
        check("A45 직접 추가 — 멜론 7,900원 → 12개 · 월 150,690원", s["rows"] == 12 and s["monthly"] == fmt(142790 + 7900) and "유지 10 · 해지 고민 1 · 해지 예정 1" == s["counts"], f"rows={s['rows']} monthly={s['monthly']} counts={s['counts']}")
        t_melon = row_text(page, "m:멜론")
        exp_melon_nd = next_due(date(2026, 12, 15), TODAY)
        check("A46 멜론 행 — 직접 추가 태그 · 다음 결제일", "직접 추가" in t_melon and f"{exp_melon_nd.month}월 {exp_melon_nd.day}일" in t_melon, t_melon.replace("\n", " | "))
        page.evaluate("""() => { const r = Array.from(document.querySelectorAll('#list .sub-row')).find(x => x.getAttribute('data-key') === 'm:멜론'); r.querySelector('.del-btn').click(); }""")
        page.wait_for_timeout(150)
        s = summary(page)
        check("A47 삭제 — 멜론 제거 → 11개 · 월 142,790원", s["rows"] == 11 and s["monthly"] == fmt(142790) and "뺐어요" in s["toast"], f"rows={s['rows']} monthly={s['monthly']} toast={s['toast']}")
        page.locator("#add-more summary").click()

        # ── 구독이 아닌 문자는 건너뛰기
        page.fill("#paste-input", "신한카드 승인 5,600원 일시불 12/20 09:12 스타벅스코리아")
        page.click("#btn-parse")
        page.wait_for_timeout(200)
        s = summary(page)
        check("A48 비구독 1회 결제는 건너뜀 — 안내 표시", (not s["skippedHidden"]) and "건너뛴 문자 1건" in s["skipped"] and "스타벅스코리아" in s["skipped"] and s["rows"] == 11, s["skipped"][:160])
        check("A49 비구독 입력 후 토스트", "찾지 못했어요" in s["toast"], s["toast"])

        # ── 터치 타깃 높이 (데스크톱)
        heights = page.evaluate("""() => Array.from(document.querySelectorAll('#list .seg-btn, #list .del-btn, .btn, .add-more summary')).filter(e => e.offsetParent !== null).map(e => ({t: e.textContent.trim().slice(0, 14), h: Math.round(e.getBoundingClientRect().height)}))""")
        low = [h for h in heights if h["h"] < 44]
        check("A50 버튼 터치 타깃 ≥ 44px (데스크톱)", len(low) == 0, f"min={min(h['h'] for h in heights)}px · 검사 {len(heights)}개" + (f" · 낮음: {low}" if low else ""))

        ctx.close()

        # ════════════════════════════════════════════════════════════
        # B. 전체 비우기 (새 컨텍스트)
        # ════════════════════════════════════════════════════════════
        ctx_b = browser.new_context(viewport={"width": 1440, "height": 900})
        pb = ctx_b.new_page()
        pb.clock.install(time=FIXED_NOW)
        attach(pb, "clear")
        pb.goto(HTML_URI)
        pb.wait_for_load_state("load")
        pb.click("#btn-sample")
        pb.wait_for_timeout(200)
        pb.click("#btn-clear")
        pb.wait_for_timeout(100)
        armed = pb.locator("#btn-clear").inner_text()
        rows_mid = summary(pb)["rows"]
        check("B01 전체 비우기 1차 클릭 — 확인 문구 · 데이터 유지", "한 번 더" in armed and rows_mid == 11, f"{armed} / rows={rows_mid}")
        pb.click("#btn-clear")
        pb.wait_for_timeout(200)
        s = summary(pb)
        ls = pb.evaluate("() => localStorage.getItem('sub-receipt:v1')")
        check("B02 전체 비우기 2차 클릭 — 0개 · localStorage 삭제", s["rows"] == 0 and s["empty"] and s["monthly"] == "0원" and ls is None and s["toast"] == "전부 비웠어요", f"rows={s['rows']} ls={ls} toast={s['toast']}")
        ctx_b.close()

        # ════════════════════════════════════════════════════════════
        # C. 모바일 390×844
        # ════════════════════════════════════════════════════════════
        ctx_m = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=1, is_mobile=True, has_touch=True)
        pm = ctx_m.new_page()
        pm.clock.install(time=FIXED_NOW)
        attach(pm, "mobile")
        pm.goto(HTML_URI)
        pm.wait_for_load_state("load")
        pm.wait_for_timeout(150)
        ov0 = pm.evaluate("() => ({sw: document.documentElement.scrollWidth, iw: window.innerWidth})")
        check("C01 모바일 390 — 첫 화면 가로 넘침 없음", ov0["sw"] <= ov0["iw"], f"scrollWidth={ov0['sw']} innerWidth={ov0['iw']}")
        shot(pm, "07-mobile-empty-390x844.png")

        pm.click("#btn-sample")
        pm.wait_for_timeout(300)
        s = summary(pm)
        ov1 = pm.evaluate("() => ({sw: document.documentElement.scrollWidth, iw: window.innerWidth})")
        check("C02 모바일 — 샘플 12건 → 11개 · 월 159,790원", s["rows"] == 11 and s["monthly"] == fmt(MONTHLY_ALL), f"rows={s['rows']} monthly={s['monthly']}")
        check("C03 모바일 — 가로 넘침 없음 (샘플 로드 후)", ov1["sw"] <= ov1["iw"], f"scrollWidth={ov1['sw']} innerWidth={ov1['iw']}")
        check("C04 모바일 — 연 환산 문구 표시", s["annual"] == "1년이면 약 192만 원!" and s["nextDate"] == exp_next_date, f"{s['annual']} / {s['nextDate']}")
        wait_toast_gone(pm)
        pm.evaluate("window.scrollTo(0, 0)")
        pm.wait_for_timeout(150)
        shot(pm, "08-mobile-loaded-390x844.png")
        shot(pm, "09-mobile-loaded-full-390x844.png", full=True)

        heights_m = pm.evaluate("""() => Array.from(document.querySelectorAll('#list .seg-btn, #list .del-btn, .btn, .add-more summary, .check-row')).filter(e => e.offsetParent !== null).map(e => ({t: (e.textContent || '').trim().slice(0, 14), h: Math.round(e.getBoundingClientRect().height), w: Math.round(e.getBoundingClientRect().width)}))""")
        low_m = [h for h in heights_m if h["h"] < 44]
        check("C05 모바일 — 터치 타깃 높이 ≥ 44px", len(low_m) == 0, f"min={min(h['h'] for h in heights_m)}px · 검사 {len(heights_m)}개" + (f" · 낮음: {low_m}" if low_m else ""))

        set_status(pm, "netflix", "해지 예정")
        pm.wait_for_timeout(200)
        s = summary(pm)
        check("C06 모바일 — 상태 토글 → 월 142,790원 · 절약 204,000원", s["monthly"] == fmt(142790) and s["saving"] == fmt(204000), f"{s['monthly']} / {s['saving']}")
        shot(pm, "10-mobile-toggled-full-390x844.png", full=True)
        ls_before = pm.evaluate("() => { try { return localStorage.getItem('sub-receipt:v1'); } catch (e) { return 'ERR:' + e.message; } }")
        pm.reload()
        pm.wait_for_load_state("load")
        pm.wait_for_timeout(250)
        s = summary(pm)
        if s["rows"] == 0:
            pm.wait_for_timeout(400)
            s = summary(pm)
        check("C07 모바일 — reload 유지 (월 142,790원 · 넷플릭스 해지 예정)", s["rows"] == 11 and s["monthly"] == fmt(142790) and row_status(pm, "netflix") == "해지 예정", f"rows={s['rows']} monthly={s['monthly']} ls_before={(ls_before or 'NONE')[:48]}")
        ctx_m.close()

        browser.close()

    # ── 전역 진단
    check("Z01 콘솔 에러 0", len(console_errors) == 0, "; ".join(console_errors)[:300] if console_errors else "0건")
    check("Z02 페이지 에러 0", len(page_errors) == 0, "; ".join(page_errors)[:300] if page_errors else "0건")
    check("Z03 외부 네트워크 요청 0 (100% 로컬)", len(external_requests) == 0, "; ".join(external_requests)[:300] if external_requests else "0건")

    passed = sum(1 for r in results if r["pass"])
    total = len(results)
    failed = [r for r in results if not r["pass"]]

    out = {
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "file": str(HTML_PATH),
        "fileBytes": HTML_PATH.stat().st_size,
        "today": TODAY.isoformat(),
        "passed": passed, "total": total, "failed": len(failed),
        "consoleErrors": console_errors, "pageErrors": page_errors, "externalRequests": external_requests,
        "results": results, "screenshots": screenshots,
    }
    (HERE / "test-results.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    md = [f"# 구독 영수증 정리 — Playwright E2E 결과", "",
          f"- 실행: {out['generatedAt']} · 기준일 {TODAY.isoformat()}",
          f"- 결과: **{passed}/{total} PASS**" + (f" · FAIL {len(failed)}" if failed else ""),
          f"- 파일: `{HTML_PATH}` ({out['fileBytes']:,} bytes)",
          f"- 콘솔 에러 {len(console_errors)} · 페이지 에러 {len(page_errors)} · 외부 요청 {len(external_requests)}", "",
          "## 검증 항목", "", "| # | 결과 | 항목 | 근거 |", "|---|---|---|---|"]
    for r in results:
        md.append(f"| | {'✅' if r['pass'] else '❌'} | {r['name']} | {str(r['detail']).replace('|', '/')[:160]} |")
    md += ["", "## 스크린샷", ""] + [f"- `{v}`" for v in screenshots.values()]
    (HERE / "test-results.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    print(f"\n==== {passed}/{total} PASS · FAIL {len(failed)} ====")
    for r in failed:
        print("  FAIL:", r["name"], "—", r["detail"])
    return 0 if not failed else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(2)
