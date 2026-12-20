"""artifact-template-1 sample (the original design doc template): the original template page plus the original viewer's comments-only panel.

Run: python tests/artifact_template_1_page.py (optionally set PLAYWRIGHT_CHROMIUM_PATH).
"""
import difflib
import io
import os
from pathlib import Path
import re
import sys
import tempfile
import threading

from PIL import Image, ImageChops
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from artifact_manager.catalog import Catalog
from artifact_manager.server import make_server
from artifact_manager.comments.storage import Comments

# The originals are private (research/ is not published); without them this test is skipped.
ORIGINAL_FILE = ROOT / 'research/design-doc-template.html'
REVIEW_FILE = ROOT / 'research/confluence-docs/assets/viewer/review-template.html'
HAVE_ORIGINALS = ORIGINAL_FILE.is_file() and REVIEW_FILE.is_file()
ORIGINAL = ORIGINAL_FILE.read_text(encoding='utf-8') if HAVE_ORIGINALS else ''
SAMPLE = (ROOT / 'artifact_manager/templates/artifact-template-1/sample.html').read_text(encoding='utf-8')
REVIEW = REVIEW_FILE.read_text(encoding='utf-8') if HAVE_ORIGINALS else ''
PATH = '/pages/artifact-template-1/sample.html'
PANEL_W = 360


def cut(html, old, new=''):
    assert html.count(old) == 1, old
    return html.replace(old, new)


def without_comments(html):
    """The sample as the plain template would be: drop exactly what the comments-only mode adds."""
    html = cut(html, '<link rel="stylesheet" href="/comments-only.css">\n')
    html = cut(html, html[html.index('<style>\n/* Comments panel'):html.index('</style>\n') + len('</style>\n')])
    banner = re.search(r'<div class="cf-banner".*\n<button class="btn btn-subtle cf-panel-toggle".*\n', REVIEW)[0]
    html = cut(html, '<body data-doc="artifact-template-1--sample" data-group="Samples" data-comments-only data-author="Reviewer">\n'
               + banner, '<body>\n')
    html = cut(html, '<div id="content">\n')
    html = cut(html, '</main>\n</div>\n</div>\n</div>\n\n<script>', '</main>\n</div>\n</div>\n\n<script>')
    return cut(html, REVIEW[REVIEW.index('<aside class="c-panel" id="c-panel">'):REVIEW.index('</body>')])


def tags(html):
    """Element structure: tag names and classes, ignoring comments, code highlighting and other attributes."""
    html = re.sub(r'<!--.*?-->', '', html, flags=re.S)
    html = re.sub(r'(<pre><code>).*?(</code></pre>)', r'\1\2', html, flags=re.S)
    return ['%s%s' % (name, '.' + cls[0] if (cls := re.findall(r'class="([^"]*)"', attrs)) else '')
            for name, attrs in re.findall(r'<(/?[a-z0-9]+)([^>]*)>', html)]


def check_source():
    reference = without_comments(SAMPLE)
    # Styles, scripts and the header comment are the original's, byte for byte.
    for block in (re.search(r'<!--.*?-->', ORIGINAL, re.S)[0], *re.findall(r'<style>.*?</style>|<script>.*?</script>', ORIGINAL, re.S)):
        assert block in reference, block[:60]
    # The current version keeps the original's structure; it only drops blocks and rows the sample does not use.
    old = reference.index('<div class="vpane" data-v="1" hidden>')
    end = reference.index('</main>\n</div>\n</div>\n', old) + len('</main>\n</div>\n</div>\n')
    current, previous = reference[:old] + reference[end:], reference[old:end]
    added = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, tags(ORIGINAL), tags(current), autojunk=False).get_opcodes():
        assert op in ('equal', 'delete', 'insert'), (op, tags(ORIGINAL)[i1:i2], tags(current)[j1:j2])
        added += tags(current)[j1:j2] if op == 'insert' else []
    assert sorted(added) == ['/a', '/button', 'a', 'button.vctl-btn'], added  # the v2 button and one table link
    # The old version is a copy of the whole pane, hidden (as the template's header comment says).
    pane = re.search(r'<div class="vpane" data-v="2">.*?</main>\n</div>\n</div>\n', current, re.S)[0]
    assert tags(previous) == tags(pane)
    return reference


def png(data, width=None):
    image = Image.open(io.BytesIO(data)).convert('RGB')
    return image.crop((0, 0, width, image.size[1])) if width else image


def check(browser, base, reference_html):
    problems = []
    for scheme in ('light', 'dark'):
        opts = dict(viewport={'width': 1440, 'height': 900}, color_scheme=scheme, locale='en-US', timezone_id='UTC')
        reference = browser.new_page(**opts)
        reference.route('http://original.localhost/**', lambda route: route.fulfill(
            body=reference_html, content_type='text/html; charset=utf-8'))
        reference.goto('http://original.localhost' + PATH)
        actual = browser.new_page(**opts)
        # CSP violations and script errors; failed requests are checked below by URL (the favicon is absent, as in the original).
        actual.on('console', lambda message: message.type in ('error', 'warning')
                  and not message.text.startswith('Failed to load resource') and problems.append(message.text))
        actual.on('pageerror', lambda error: problems.append(str(error)))
        actual.on('response', lambda response: response.status >= 400 and not response.url.endswith('/favicon.ico')
                  and problems.append(f'{response.status} {response.url}'))
        actual.add_init_script("localStorage.setItem('cf-author', 'Reviewer')")
        actual.goto(base + '/?page=artifact-template-1/sample')
        expect(actual).to_have_url(base + PATH)
        expect(actual.locator('#c-list')).to_contain_text('No open comments')
        expect(actual.locator('body')).to_have_class('panel-open')
        toggle = actual.locator('#panel-btn')

        # The template has no page sidebar of its own, so the app adds the overlay page list.
        nav = actual.locator('am-template-nav')
        expect(nav.locator('.open-btn')).to_be_visible()

        def same(name, width=None):
            # The panel toggle and the page-list button float over the doc's top margin;
            # everything else must match pixel for pixel.
            for extra in (toggle, nav):
                extra.evaluate('b => b.style.visibility = "hidden"')
            for full in (False, True):
                shots = [png(page.screenshot(full_page=full, animations='disabled'), width) for page in (reference, actual)]
                # Chromium's rendering jitters between captures, even of the same page: colours by 1-2/255,
                # and now and then a single antialiased pixel. A real difference changes many pixels.
                same_pixels = shots[0].size == shots[1].size and sum(
                    ImageChops.difference(*shots).convert('L').point(lambda v: 1 if v > 2 else 0).histogram()[1:]) <= 4
                if not same_pixels and os.getenv('DESIGN_SHOTS'):
                    diff = ImageChops.difference(*shots)
                    print('DIFF', scheme, name, full, diff.getbbox(), max(diff.getextrema(), key=lambda e: e[1]))
                    for label, shot in zip(('ref', 'app'), shots):
                        shot.save(Path(os.environ['DESIGN_SHOTS']) / f'{scheme}-{name}-{full}-{label}.png')
                assert same_pixels, (scheme, name, full)
            for extra in (toggle, nav):
                extra.evaluate('b => b.style.visibility = ""')

        # Panel open: the doc lays out in the width left of the panel, exactly as the original at that width.
        reference.set_viewport_size({'width': 1440 - PANEL_W, 'height': 900})
        same('panel open', 1440 - PANEL_W)
        assert actual.locator('#c-panel').bounding_box() == dict(x=1440 - PANEL_W, y=0, width=PANEL_W, height=900)
        for page in (reference, actual):
            page.get_by_role('button', name='v1', exact=True).click()
            expect(page.get_by_role('heading', name='Personal reading list')).to_be_visible()
        same('v1', 1440 - PANEL_W)
        for page in (reference, actual):
            page.get_by_role('button', name='v2', exact=True).click()
        # Panel closed: identical to the original at full width.
        toggle.click()
        expect(actual.locator('body')).not_to_have_class('panel-open')
        reference.set_viewport_size({'width': 1440, 'height': 900})
        same('panel closed')
        toggle.click()
        reference.close()
        actual.close()
    assert not problems, problems


def check_comments(browser, base):
    page = browser.new_page(viewport={'width': 1440, 'height': 900})
    page.add_init_script("localStorage.setItem('cf-author', 'Reviewer')")
    page.goto(base + PATH)
    # The same word is in the hidden v1 pane; the comment must anchor to the visible one.
    cell = page.locator('.vpane[data-v="2"] td').filter(has_text='Unanswerable')
    cell.dblclick(position={'x': 20, 'y': 10})
    page.locator('#ic-fab').click()
    expect(page.locator('#ic-quote')).to_have_text('Unanswerable')
    # The selection popup sits above the doc's own version control.
    save = page.locator('#ic-save')
    box = save.bounding_box()
    assert page.evaluate('([x, y]) => document.elementFromPoint(x, y).id', [box['x'] + 5, box['y'] + 5]) == 'ic-save'
    page.locator('#ic-text').fill('Who answers this today?')
    save.click()
    card = page.locator('.c-card').filter(has_text='Who answers this today?')
    card.get_by_role('button', name='Reply', exact=True).click()
    box = card.locator('.c-replybox.open')
    box.locator('textarea').fill('Support, by hand')
    box.get_by_role('button', name='Reply', exact=True).click()
    expect(card.locator('.c-reply .c-body')).to_have_text('Support, by hand')
    page.reload()
    expect(cell.locator('mark.ic-mark')).to_have_text('Unanswerable')
    expect(page.locator('.vpane[data-v="1"] mark.ic-mark')).to_have_count(0)
    expect(card.locator('.c-reply .c-body')).to_have_text('Support, by hand')
    # The comment UI keeps the viewer's look: the doc's own p and a rules do not restyle it.
    assert card.locator('.c-body').first.evaluate('e => getComputedStyle(e).marginTop') == '6px'
    page.close()


def main():
    if not HAVE_ORIGINALS:
        print('Skipped: compares with the original templates in research/, which are private and not in this checkout.')
        return
    reference_html = check_source()
    with tempfile.TemporaryDirectory() as workspace:
        root = Path(workspace)
        with make_server(0, Catalog(root / 'templates'), Comments(root / 'comments.sqlite3')) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_PATH') or None)
                    try:
                        base = f'http://127.0.0.1:{server.server_port}'
                        check(browser, base, reference_html)
                        check_comments(browser, base)
                    finally:
                        browser.close()
            finally:
                server.shutdown()
                worker.join()
    print('artifact-template-1 page checks passed.')


if __name__ == '__main__':
    main()
