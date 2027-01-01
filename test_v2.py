#!/usr/bin/env python3
"""sub-receipt v2 검증 — 절감 가능액 요약 · 해지 우선순위 체크리스트 · 절감 CSV/JSON · 정리 이력.
결과: v2-results.json · 스크린샷: v2-shots/
"""
import json, csv, io
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
HTML_URI = (ROOT / 'index.html').resolve().as_uri()
SHOTS = ROOT / 'v2-shots'
SHOTS.mkdir(exist_ok=True)
FIXED_NOW = '2026-12-30T12:00:00+09:00'

checks = []
def check(name, ok, detail=''):
    checks.append({'name': name, 'pass': bool(ok), 'detail': str(detail)[:300]})
    print(('PASS ' if ok else 'FAIL ') + name + (' — ' + str(detail)[:160] if detail != '' else ''))

console_errors, page_errors, external = [], [], []
def hook(page):
    page.on('console', lambda m: console_errors.append(m.text) if m.type == 'error' else None)
    page.on('pageerror', lambda e: page_errors.append(str(e)))
    page.on('request', lambda r: external.append(r.url) if not r.url.startswith('file://') and not r.url.startswith('data:') and not r.url.startswith('blob:') else None)

def set_status(page, key, st):
    page.evaluate("""([k, st]) => { const r = Array.from(document.querySelectorAll('#list .sub-row')).find(x => x.getAttribute('data-key') === k); r.querySelector(`.seg-btn[data-status="${st}"]`).click(); }""", [key, st])
    page.wait_for_timeout(120)

def txt(page, sel):
    return page.evaluate("(s) => (document.querySelector(s)?.textContent || '').trim()", sel)

with sync_playwright() as p:
    browser = p.chromium.launch(args=['--no-sandbox'])
    ctx = browser.new_context(viewport={'width': 1440, 'height': 900}, locale='ko-KR', accept_downloads=True)
    page = ctx.new_page(); hook(page)
    page.clock.install(time=FIXED_NOW)
    page.goto(HTML_URI); page.wait_for_timeout(250)

    # 1) 초기 — 절감 요약 0원 · 체크리스트 요약 숨김 · 이력 빈 상태
    check('초기 절감 요약 0원', txt(page, '#sv-think') == '0원' and txt(page, '#sv-all') == '0원' and txt(page, '#sv-top3') == '0원')
    check('초기 체크리스트 진행률 숨김', page.locator('#ckSummary').is_hidden())
    check('초기 이력 빈 안내', '아직 정리 이력이 없어요' in txt(page, '#historyList'))

    # 2) 샘플 12건
    page.click('#btn-sample'); page.wait_for_timeout(300)
    check('샘플 12건 → 11개 · 월 159,790원', txt(page, '#sum-monthly').replace(' ', '') == '159,790원', txt(page, '#sum-monthly'))
    check('유지 11개만 있으면 절감 요약은 0원', txt(page, '#sv-think') == '0원' and '대상 없음' in txt(page, '#sv-top3-sub'), txt(page, '#sv-top3-sub'))
    check('샘플 직후 첫 이력 기록', '첫 정리 기록' in txt(page, '#historyDelta') and '159,790원' in txt(page, '#historyDelta'), txt(page, '#historyDelta'))

    # 3) 상태 3개 변경 → 절감 시나리오
    set_status(page, 'netflix', '해지 예정')
    set_status(page, 'chatgpt', '해지 고민')
    set_status(page, 'claude', '해지 고민')
    check('해지 고민 모두 해지 = (29,000+29,000)×12', txt(page, '#sv-think') == '696,000원' and '월 58,000원' in txt(page, '#sv-think-sub'), txt(page, '#sv-think') + ' / ' + txt(page, '#sv-think-sub'))
    check('전부 정리 = (58,000+17,000)×12', txt(page, '#sv-all') == '900,000원' and '월 75,000원' in txt(page, '#sv-all-sub'), txt(page, '#sv-all'))
    check('상위 3개만 해지 = 전부와 동일 900,000원', txt(page, '#sv-top3') == '900,000원' and '대상 3개' in txt(page, '#sv-top3-sub'), txt(page, '#sv-top3-sub'))

    # 4) 우선순위 체크리스트
    rows = page.locator('#checklist .check-row')
    check('체크리스트 3건', rows.count() == 3, rows.count())
    order = page.evaluate("() => Array.from(document.querySelectorAll('#checklist .check-row')).map(r => r.getAttribute('data-key'))")
    check('우선순위 순서 — ChatGPT(29,000) → Claude(29,000) → 넷플릭스(17,000·가중)', order == ['chatgpt', 'claude', 'netflix'], order)
    badges = page.evaluate("() => Array.from(document.querySelectorAll('#checklist .rank-badge')).map(b => b.textContent.trim())")
    check('순위 배지 1·2·3순위', badges == ['1순위', '2순위', '3순위'], badges)
    r1 = rows.nth(0).inner_text().replace('\n', ' | ')
    check('1순위 사유·연 절감액', '월 금액이 가장 커요' in r1 and '연 348,000원 절약' in r1, r1[:120])
    r3 = rows.nth(2).inner_text().replace('\n', ' | ')
    check('3순위(해지 예정) 사유', '이미 해지 예정' in r3 and '연 204,000원 절약' in r3, r3[:120])
    check('진행률 요약 — 3개 중 0개 · 남은 연 900,000원', txt(page, '#ckSummaryText') == '3개 중 0개 해지 완료' and txt(page, '#ckRemainText') == '남은 절감액 연 900,000원', txt(page, '#ckSummaryText') + ' / ' + txt(page, '#ckRemainText'))
    check('진행률 바 0%', page.locator('#ckBar').evaluate('e => e.style.width') == '0%')

    # 5) 체크 → 진행률/남은 절감액 갱신
    page.locator('#checklist .check-row:has-text("ChatGPT Plus")').click(); page.wait_for_timeout(150)
    check('1개 체크 → 진행률 1/3 · 남은 연 552,000원', txt(page, '#ckSummaryText') == '3개 중 1개 해지 완료' and txt(page, '#ckRemainText') == '남은 절감액 연 552,000원', txt(page, '#ckRemainText'))
    check('진행률 바 33%', page.locator('#ckBar').evaluate('e => e.style.width') == '33%', page.locator('#ckBar').evaluate('e => e.style.width'))
    page.locator('#checklist .check-row:has-text("Claude Pro")').click(); page.wait_for_timeout(100)
    page.locator('#checklist .check-row:has-text("넷플릭스")').click(); page.wait_for_timeout(150)
    check('모두 체크 → 모두 정리 문구 · 바 100%', txt(page, '#ckSummaryText') == '3개 중 3개 해지 완료' and txt(page, '#ckRemainText') == '모두 정리 — 연 900,000원 절약' and page.locator('#ckBar').evaluate('e => e.style.width') == '100%', txt(page, '#ckRemainText'))

    page.evaluate('window.scrollTo(0, 0)'); page.wait_for_timeout(120)
    page.screenshot(path=str(SHOTS / 'desktop-savings-receipt.png'))
    page.locator('#check-title').scroll_into_view_if_needed(); page.wait_for_timeout(200)
    page.screenshot(path=str(SHOTS / 'desktop-priority-checklist.png'))

    # 6) 절감 우선순위 CSV
    with page.expect_download() as dl:
        page.locator('#btn-savings-csv').click()
    f = SHOTS / '_savings.csv'; dl.value.save_as(str(f))
    raw = f.read_bytes().decode('utf-8-sig')
    rows_csv = list(csv.reader(io.StringIO(raw)))
    f.unlink()
    check('절감 CSV 파일명', dl.value.suggested_filename == '절감-우선순위-2026-12-30.csv', dl.value.suggested_filename)
    check('절감 CSV 헤더', rows_csv[0] == ['해지 우선순위', '구독', '월 금액(원)', '상태', '연 절감액(원)', '해지 방법', '해지 완료'], rows_csv[0])
    check('절감 CSV 1행 — ChatGPT 1순위·연 348,000·완료 Y', rows_csv[1][:5] == ['1', 'ChatGPT Plus', '29000', '해지 고민', '348000'] and rows_csv[1][6] == 'Y', rows_csv[1][:7])
    check('절감 CSV 3행 — 넷플릭스 3순위', rows_csv[3][:3] == ['3', '넷플릭스', '17000'], rows_csv[3][:3])

    # 7) JSON 확장
    with page.expect_download() as dl2:
        page.locator('#btn-json').click()
    jf = SHOTS / '_sub.json'; dl2.value.save_as(str(jf))
    j = json.loads(jf.read_text(encoding='utf-8')); jf.unlink()
    sc = j['summary'].get('savingScenarios', {})
    check('JSON — savingScenarios 3종', sc == {'thinkAnnual': 696000, 'allAnnual': 900000, 'top3Annual': 900000}, sc)
    check('JSON — history 배열', isinstance(j.get('history'), list) and len(j['history']) >= 1 and j['history'][-1]['monthly'] == 142790, j.get('history'))
    ni = [x for x in j['items'] if x['name'] == '넷플릭스'][0]
    check('JSON — 항목 priority·annualSavingIfCanceled', ni.get('priority') == 3 and ni.get('annualSavingIfCanceled') == 204000, (ni.get('priority'), ni.get('annualSavingIfCanceled')))

    # 8) 정리 이력 — 어제 기록을 심고 reload → 지난 기록 대비 변화
    page.evaluate("""() => {
      const h = JSON.parse(localStorage.getItem('sub-receipt:history:v1'));
      h.unshift({ date:'2026-12-29', monthly:159790, annual:159790*12, savingAnnual:0, count:11 });
      localStorage.setItem('sub-receipt:history:v1', JSON.stringify(h));
    }""")
    page.reload(); page.wait_for_timeout(300)
    delta = txt(page, '#historyDelta')
    check('지난 기록 대비 ▼17,000원 절약', '지난 기록(12월 29일)' in delta and '159,790원' in delta and '142,790원' in delta and '▼17,000원 절약' in delta, delta)
    check('이력 목록 2줄', page.locator('#historyList .history-item').count() == 2, page.locator('#historyList .history-item').count())
    first = page.locator('#historyList .history-item').first.inner_text().replace('\n', ' ')
    check('이력 첫 줄 — 오늘 142,790원 · ▼17,000원', '12월 30일' in first and '142,790원' in first and '▼17,000원' in first, first)
    page.locator('#history-title').scroll_into_view_if_needed(); page.wait_for_timeout(200)
    page.screenshot(path=str(SHOTS / 'desktop-history.png'))

    # reload 후 상태·체크 유지 + 같은 날 이력은 한 칸 유지
    check('reload 후 체크 3건 유지', page.locator('#checklist input:checked').count() == 3, page.locator('#checklist input:checked').count())
    hist_before = page.evaluate("() => JSON.parse(localStorage.getItem('sub-receipt:history:v1')).length")
    set_status(page, 'notion', '해지 고민'); page.wait_for_timeout(150)
    hist_after = page.evaluate("() => JSON.parse(localStorage.getItem('sub-receipt:history:v1')).length")
    check('같은 날 상태 변경 → 이력 칸 수 유지(오늘 칸만 갱신)', hist_before == hist_after == 2, f'{hist_before} -> {hist_after}')
    check('오늘 칸 월 구독료은 그대로 142,790(해지 고민은 포함)', page.evaluate("() => JSON.parse(localStorage.getItem('sub-receipt:history:v1')).slice(-1)[0].monthly") == 142790)
    check('체크리스트 4건으로 증가', page.locator('#checklist .check-row').count() == 4, page.locator('#checklist .check-row').count())
    ov = page.evaluate('document.documentElement.scrollWidth - window.innerWidth')
    check('데스크톱 가로 넘침 0', ov <= 0, ov)
    ctx.close()

    # ── 모바일 390 ──
    mctx = browser.new_context(viewport={'width': 390, 'height': 844}, locale='ko-KR', is_mobile=True, has_touch=True)
    mp = mctx.new_page(); hook(mp)
    mp.clock.install(time=FIXED_NOW)
    mp.goto(HTML_URI); mp.wait_for_timeout(250)
    mp.click('#btn-sample'); mp.wait_for_timeout(300)
    set_status(mp, 'chatgpt', '해지 고민'); set_status(mp, 'netflix', '해지 예정')
    mp.locator('#savingBox').scroll_into_view_if_needed(); mp.wait_for_timeout(200)
    mov = mp.evaluate('document.documentElement.scrollWidth - window.innerWidth')
    check('모바일 가로 넘침 0 (절감 요약)', mov <= 0, mov)
    sb = mp.locator('#savingBox').bounding_box()
    check('모바일 절감 요약 박스 뷰포트 안', sb and sb['x'] >= 0 and sb['x'] + sb['width'] <= 390.5, sb)
    mp.screenshot(path=str(SHOTS / 'mobile-savings.png'))
    mp.locator('#ckSummary').scroll_into_view_if_needed(); mp.wait_for_timeout(200)
    mov2 = mp.evaluate('document.documentElement.scrollWidth - window.innerWidth')
    check('모바일 가로 넘침 0 (우선순위 체크리스트)', mov2 <= 0, mov2)
    for sel in ['#ckSummary', '#checklist .check-row']:
        b = mp.locator(sel).first.bounding_box()
        if not (b and b['x'] >= -0.5 and b['x'] + b['width'] <= 390.5):
            check(f'모바일 {sel} 뷰포트 안', False, b); break
    else:
        check('모바일 체크리스트 카드 뷰포트 안', True)
    h = mp.locator('#btn-savings-csv').bounding_box()['height']
    check('모바일 절감 CSV 버튼 터치 높이 ≥ 44px', h >= 44, h)
    mp.screenshot(path=str(SHOTS / 'mobile-checklist.png'))
    mp.locator('#history-title').scroll_into_view_if_needed(); mp.wait_for_timeout(200)
    mov3 = mp.evaluate('document.documentElement.scrollWidth - window.innerWidth')
    check('모바일 가로 넘침 0 (이력)', mov3 <= 0, mov3)
    mp.screenshot(path=str(SHOTS / 'mobile-history.png'))
    mctx.close()

    # ── 결제일 당일(D-0) — ‘오늘 결제’ 표시 ──
    dctx = browser.new_context(viewport={'width': 1440, 'height': 900}, locale='ko-KR')
    dp = dctx.new_page(); hook(dp)
    dp.clock.install(time='2026-12-01T12:00:00+09:00')
    dp.goto(HTML_URI); dp.wait_for_timeout(250)
    # 지난달 1일 결제 → 이번 달 1일(오늘)이 결제일
    dp.locator('#add-more summary').click(); dp.wait_for_timeout(150)
    dp.fill('#add-name', '멜론 정기'); dp.fill('#add-amount', '7,900'); dp.fill('#add-date', '2026-11-01')
    dp.click('#btn-add'); dp.wait_for_timeout(300)
    nd = txt(dp, '#sum-next-date')
    check('결제일 당일 → 다음 결제 예정 “12월 1일 (오늘 결제)”', nd == '12월 1일 (오늘 결제)', nd)
    check('당일 결제 상세 = 멜론 정기', '멜론 정기' in txt(dp, '#sum-next-detail'), txt(dp, '#sum-next-detail'))
    dctx.close()
    browser.close()

check('콘솔 에러 0', len(console_errors) == 0, console_errors[:3])
check('페이지 에러 0', len(page_errors) == 0, page_errors[:3])
check('외부 요청 0', len(external) == 0, external[:3])

passed = sum(1 for c in checks if c['pass'])
out = {'total': len(checks), 'passed': passed, 'failed': len(checks) - passed, 'checks': checks,
       'console_errors': console_errors, 'page_errors': page_errors, 'external_requests': external}
(ROOT / 'v2-results.json').write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
print(f"\n=== v2 {passed}/{len(checks)} PASS · FAIL {len(checks)-passed} ===")
