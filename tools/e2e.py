"""Click-through in Chrome with a fake microphone and offline providers.
Usage: python tools/e2e.py <screenshot dir>  (needs requirements-dev.txt and Google Chrome)"""
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

from playwright.sync_api import expect, sync_playwright

out, port = sys.argv[1], 8766
env = dict(os.environ, DATA_DIR=tempfile.mkdtemp(), PARENT_PIN="4711",
           STT_PROVIDER="fake", STORY_PROVIDER="fake", TTS_PROVIDER="fake", IMAGE_PROVIDER="fake")
server = subprocess.Popen([sys.executable, "-m", "uvicorn", "--factory", "app.main:create_app",
                           "--port", str(port)], env=env)
try:
    for _ in range(50):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health")
            break
        except OSError:
            time.sleep(0.2)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", args=[
            "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"])
        context = browser.new_context(viewport={"width": 820, "height": 1180}, permissions=["microphone"])
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: m.type == "error" and errors.append(m.text))
        page.goto(f"http://127.0.0.1:{port}/")
        page.click("#new")

        def tell():
            page.click("#mic")
            page.wait_for_timeout(1500)
            page.click("#mic")

        tell()
        expect(page.locator(".page")).to_have_count(1, timeout=10000)
        expect(page.locator("#mic")).to_be_enabled()
        tell()
        expect(page.locator(".page")).to_have_count(2, timeout=10000)
        expect(page.locator("#rewrite")).to_be_enabled()
        page.click("#rewrite")
        expect(page.locator("#mic")).to_be_enabled(timeout=10000)
        expect(page.locator(".page img.picture")).to_have_count(2, timeout=15000)
        page.locator(".page .tools button", has_text="🖍️").first.click()
        expect(page.locator("#viewerImage")).to_be_visible(timeout=15000)
        with page.expect_download() as download:
            page.click("#viewerDownload")
        assert download.value.suggested_filename == "The sneezing egg 1.png"
        page.screenshot(path=f"{out}/coloring.png")
        page.click("#viewerClose")
        page.click("#help")
        page.screenshot(path=f"{out}/story.png")
        page.click("#pictures button[data-motif=dragon]")
        expect(page.locator(".page")).to_have_count(3, timeout=10000)
        expect(page.locator("#mic")).to_be_enabled(timeout=10000)
        page.click("#back")
        expect(page.locator(".book")).to_have_count(1)
        page.screenshot(path=f"{out}/home.png")
        page.click(".book")
        expect(page.locator(".page")).to_have_count(3)
        player, toggle = page.locator("#player"), page.locator("#toggle")
        expect(page.locator(".page.speaking")).to_have_count(1)  # the last part starts by itself
        expect(toggle).to_have_text("⏸️")
        page.click("#stop")
        expect(player).to_be_hidden()
        expect(page.locator(".page.speaking")).to_have_count(0)
        page.click("#all")
        expect(page.locator("#count")).to_have_text("1/3")
        page.click("#toggle")
        expect(toggle).to_have_text("▶️")
        page.screenshot(path=f"{out}/paused.png")
        page.wait_for_timeout(3500)
        expect(page.locator("#count")).to_have_text("1/3")  # paused means paused
        page.click("#toggle")
        expect(page.locator("#count")).to_have_text("2/3", timeout=6000)
        expect(page.locator(".page").nth(1)).to_have_class("page speaking")
        page.wait_for_timeout(900)
        page.screenshot(path=f"{out}/playing.png")
        expect(player).to_be_hidden(timeout=10000)
        page.locator(".page .listen").first.click()
        expect(page.locator(".page .listen").first).to_have_text("⏸️")
        page.locator(".page .listen").first.click()
        expect(page.locator(".page .listen").first).to_have_text("▶️")
        page.click("#finish")
        page.screenshot(path=f"{out}/finish_ask.png")
        page.click("#finishYes")
        expect(page.locator("#next")).to_be_visible(timeout=10000)
        expect(page.locator("#mic")).to_be_hidden()
        expect(page.locator(".page")).to_have_count(4)
        page.screenshot(path=f"{out}/finished.png")
        page.click("#back")
        expect(page.locator(".book i")).to_have_text("🏁")
        page.hover("#parents")
        page.mouse.down()
        page.wait_for_timeout(3300)
        page.mouse.up()
        page.fill("#pin", "4711")
        page.click("#pinForm button")
        expect(page.locator("#settingsForm select")).to_have_count(5)
        assert not errors, errors
        browser.close()
    print("click-through ok")
finally:
    server.terminate()
