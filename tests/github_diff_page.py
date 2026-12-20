"""End-to-end check for the offline working-tree review; no GitHub service required."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from artifact_manager.catalog import Catalog
from artifact_manager.server import make_server
from artifact_manager.comments.storage import Comments


def main():
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        repo = root / 'checkout'
        subprocess.run(['git', 'init', '-q', str(repo)], check=True)
        sample = repo / 'sample.py'
        source = repo / 'src' / 'module.py'
        source.parent.mkdir()
        baseline = '\n'.join(f'# unchanged line {n}' for n in range(100))
        source.write_text(baseline + '\n', encoding='utf8')
        subprocess.run(['git', 'add', 'src/module.py'], cwd=repo, check=True)
        subprocess.run(['git', '-c', 'user.name=Fixture', '-c', 'user.email=test@localhost', '-c', 'commit.gpgsign=false', 'commit', '-qm', 'browser test baseline'], cwd=repo, check=True)
        source.write_text(baseline.replace('# unchanged line 50', 'answer = 42') + '\n', encoding='utf8')
        sample.write_text('print("<script>example</script>")\n', encoding='utf8')
        with make_server(0, Catalog(root / 'templates'), Comments(root / 'store.sqlite3'), repo) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_PATH') or None)
                    page = browser.new_page()
                    base = f'http://127.0.0.1:{server.server_port}'
                    errors, external = [], []
                    page.on('pageerror', lambda e: errors.append(str(e)))
                    page.on('request', lambda r: external.append(r.url) if not r.url.startswith(base + '/') else None)
                    page.goto(base + '/?page=github-diff/local')
                    expect(page).to_have_url(base + '/pages/github-diff/local.html')
                    expect(page.get_by_text('<script>example</script>', exact=False).last).to_be_visible()
                    page.get_by_role('button', name='Split', exact=True).click()
                    expect(page.get_by_text('sample.py', exact=False).last).to_be_visible()
                    aside = page.locator('#file-sidebar')
                    bar = page.get_by_role('separator', name='Resize file tree')
                    start = aside.bounding_box()['width']
                    point = bar.bounding_box()
                    x, y = point['x'] + point['width']/2, point['y'] + 12
                    page.mouse.move(x,y); page.mouse.down(); page.mouse.move(x+70,y,steps=6); page.mouse.up()
                    assert aside.bounding_box()['width'] >= start + 60
                    bar.focus(); bar.press('ArrowLeft')
                    width = aside.bounding_box()['width']
                    page.get_by_role('button', name='Hide file tree').click()
                    expect(aside).to_be_hidden()
                    page.reload()
                    expect(aside).to_be_hidden()
                    page.get_by_role('button', name='Show file tree').click()
                    assert abs(aside.bounding_box()['width'] - width) < 2
                    highlighted = page.locator('td.src').filter(has_text='answer = 42').first
                    expect(highlighted.locator('span').first).to_be_visible()
                    module = page.locator('.card').filter(has=page.locator('summary .name', has_text='src/module.py'))
                    viewed = module.get_by_role('checkbox', name='Viewed')
                    viewed.check()
                    expect(module).not_to_have_attribute('open', '')
                    page.reload()
                    expect(viewed).to_be_checked()
                    page.get_by_role('link', name='module.py', exact=False).click()
                    expect(module.locator('.code')).to_be_visible()
                    expect(module.get_by_text('# unchanged line 10', exact=False)).to_have_count(0)
                    # GitHub's hunk expander: 20 more lines above the hunk per click; the @@ row stays above them.
                    hunk = module.locator('tr.hunk').first
                    expect(hunk.locator('.hunk-code')).to_contain_text('@@ -48,7 +48,7 @@')
                    hunk.get_by_role('button', name='Expand Up').click()
                    expect(module.get_by_text('# unchanged line 27', exact=True)).to_be_visible()
                    expect(module.get_by_text('# unchanged line 26', exact=True)).to_have_count(0)
                    # Closing the gap completely removes the @@ row, as on GitHub.
                    hunk.get_by_role('button', name='Expand Up').click()
                    hunk.get_by_role('button', name='Expand Up').click()
                    expect(module.get_by_text('# unchanged line 0', exact=True)).to_be_visible()
                    expect(module.locator('tr.hunk', has_text='@@ -48,7 +48,7 @@')).to_have_count(0)
                    # The file header's Expand all shows every line, and collapses back.
                    module.get_by_role('button', name='Expand all').click()
                    expect(module.get_by_text('# unchanged line 10', exact=True)).to_be_visible()
                    expect(module.locator('tr.hunk')).to_have_count(0)
                    module.get_by_role('button', name='Collapse expanded lines').click()
                    expect(module.get_by_text('# unchanged line 10', exact=True)).to_have_count(0)
                    # Only the chevron collapses a file; clicking the header elsewhere does not.
                    module.locator('summary .name').click()
                    expect(module).to_have_attribute('open', '')
                    module.get_by_role('button', name='Toggle diff contents').click()
                    expect(module).not_to_have_attribute('open', '')
                    module.get_by_role('button', name='Toggle diff contents').click()
                    expect(module.locator('.code')).to_be_visible()
                    source.write_text(baseline.replace('# unchanged line 50', 'answer = 43') + '\n', encoding='utf8')
                    sample.write_text('print("Updated locally")\n', encoding='utf8')
                    page.get_by_role('button', name='Refresh', exact=False).click()
                    expect(page.get_by_text('Updated locally', exact=False).last).to_be_visible()
                    expect(viewed).not_to_be_checked()
                    assert not errors and not external, (errors, external)
                    browser.close()
            finally:
                server.shutdown()
                thread.join()
    print('Local diff browser check passed.')


if __name__ == '__main__':
    main()
