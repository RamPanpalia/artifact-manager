"""Saved versions of a Confluence doc in the browser: page header, Changes button, history and comparison.

Run: python tests/versions_page.py (optionally set PLAYWRIGHT_CHROMIUM_PATH).
"""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from urllib.request import Request, urlopen

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from artifact_manager.catalog import Catalog
from artifact_manager.comments.storage import Comments
from artifact_manager.server import make_server

DOC = 'confluence-doc--retries'
SAMPLE = (ROOT / 'artifact_manager/templates/confluence-doc/sample.html').read_text(encoding='utf-8')


def check(page, base, write):
    def save(path, **data):
        request = Request(base + path, data=json.dumps({'doc': DOC, **data}).encode(), method='POST',
                          headers={'Content-Type': 'application/json'})
        urlopen(request, timeout=5).close()

    url = base + '/pages/confluence-doc/retries.html'
    history = page.locator('#cf-meta a', has_text='Page history')
    summary = page.locator('.diff-bar .diff-sum')
    write('alpha')
    page.goto(url)
    expect(page.locator('#content')).to_contain_text('alpha')
    page.wait_for_load_state('networkidle')
    expect(history).to_have_count(0)  # nothing saved yet

    save('/api/versions', note='Initial version')
    page.locator('#refresh-btn').click()
    expect(history).to_be_visible()
    expect(page.locator('#cf-meta')).to_contain_text('v1')

    # Unsaved edits compare with the latest version; once saved, with the one before.
    write('bravo')
    page.goto(url + '?changes')
    expect(summary).to_contain_text('Unsaved changes since v1')
    expect(page.locator('#content ins.diff').first).to_contain_text('bravo')
    expect(page.locator('#content del.diff').first).to_contain_text('alpha')
    save('/api/versions', note='Say bravo')
    page.reload()
    expect(summary).to_contain_text('Changes in v2')
    expect(summary).to_contain_text('Say bravo')

    # A published version becomes the base of Changes.
    write('charlie')
    save('/api/versions', note='Say charlie')
    save('/api/versions/published', v=1)
    page.reload()
    expect(summary).to_contain_text('Changes since the published Confluence version (v1)')
    expect(page.locator('#content del.diff').first).to_contain_text('alpha')

    # History lists every version, shows an old one, and compares two.
    history.click()
    rows = page.locator('.hist-table tbody tr')
    expect(rows).to_have_count(3)
    expect(rows.first).to_contain_text('Say charlie')
    expect(page.get_by_role('link', name='Back to page')).to_have_attribute('href', '/pages/confluence-doc/retries.html')
    rows.last.get_by_role('link', name='View').click()
    expect(page.locator('#content')).to_contain_text('alpha')
    page.goto(f'{base}/history.html?doc={DOC}&v=1&compare=2')
    expect(page.locator('#content ins.diff').first).to_contain_text('bravo')
    expect(page.locator('#h-banner')).to_contain_text('Say bravo')

    # The bundled sample still has its own two versions.
    page.goto(base + '/history.html?doc=sample')
    expect(rows).to_have_count(2)


def check_diff(page, base):
    """The served diff.js gives the original's result, without its cost on long documents."""
    page.goto(base + '/history.html?doc=sample')
    page.evaluate('() => { window.served = window.cfDiffHtml; }')
    page.add_script_tag(path=str(ROOT / 'artifact_manager/web/original/diff.js'))
    different = page.evaluate('''() => {
      let seed = 7;
      const random = n => (seed = (seed * 48271) % 2147483647) % n;
      const words = ['a', 'b', 'c', 'retry', 'charge', '<b>x</b>', '<br>', '<p>one two</p>', '<tr><td>a</td></tr>'];
      const html = size => Array.from({length: random(size + 1)}, () => words[random(words.length)]).join(' ');
      const pairs = [['', ''], ['', 'a b'], ['a b', ''], ['a', 'a']];
      for (let i = 0; i < 600; i++) {
        const parts = [html(12), html(12), html(12)];
        pairs.push(i % 2 ? [html(40), html(40)] : [parts.join(' '), [parts[0], html(6), parts[2]].join(' ')]);
      }
      return pairs.filter(([a, b]) => JSON.stringify(served(a, b)) !== JSON.stringify(cfDiffHtml(a, b)));
    }''')
    assert not different, different[:3]
    took = page.evaluate('''() => {
      const text = word => '<p>' + Array.from({length: 5000}, (_, i) => word + i).join(' ') + '</p>';
      const start = performance.now();
      served(text('old'), text('new'));
      return performance.now() - start;
    }''')
    assert took < 5000, f'rewriting 5,000 words took {took:.0f} ms'


def main():
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / 'templates' / 'confluence-doc'
        folder.mkdir(parents=True)
        (folder / 'template.json').write_text(json.dumps({'pages': [
            {'id': 'retries', 'title': 'Retries', 'file': 'retries.html'}]}), encoding='utf-8')

        def write(word):
            (folder / 'retries.html').write_text(SAMPLE.replace('formatting and review controls', word), encoding='utf-8')

        write('alpha')
        server = make_server(0, Catalog(Path(tmp) / 'templates'), Comments(Path(tmp) / 'review.sqlite3'))
        server.RequestHandlerClass.log_message = lambda *args: None
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=os.environ.get('PLAYWRIGHT_CHROMIUM_PATH'))
                page = browser.new_page(viewport={'width': 1440, 'height': 900})
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                base = f'http://127.0.0.1:{server.server_port}'
                check(page, base, write)
                check_diff(page, base)
                assert not errors, errors
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
    print('versions page: ok')


if __name__ == '__main__':
    main()
