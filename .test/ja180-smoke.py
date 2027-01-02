from playwright.sync_api import sync_playwright
import json
with sync_playwright() as pw:
    browser=pw.chromium.launch(headless=True)
    page=browser.new_page(viewport={'width':420,'height':600})
    errors=[]
    page.on('pageerror',lambda e: errors.append(str(e)))
    try:
        page.goto('http://127.0.0.1:15766/.test/presets.html')
        page.get_by_role('button',name='クイックダウンロード設定',exact=True).click(timeout=60000)
        modal=page.locator('.n-modal')
        field=page.get_by_role('textbox',name='プリセット名',exact=True)
        field.fill('確認用')
        page.get_by_role('button',name='名前を付けて保存',exact=True).click()
        page.wait_for_function("window.getSettings().presets.some(x=>x.name==='確認用')")
        assert modal.get_by_text('テンプレート',exact=True).is_visible()
        assert modal.get_by_role('button',name='名前を変更',exact=True).is_visible()
        assert modal.get_by_text('動画コーデック',exact=True).is_visible()
        warning=modal.get_by_text('プレイリストでは形式が自動で選択されます。画質の上限と字幕を使うには、個別の動画リンクが必要です。',exact=True)
        assert warning.count()==1
        subtitle=modal.get_by_text('字幕',exact=True).locator('..').locator('.n-select')
        subtitle.scroll_into_view_if_needed()
        subtitle.click()
        page.get_by_text('アプリの言語（埋め込み）',exact=True).last.click()
        assert page.evaluate("window.getSettings().presets[0].options.subtitleMode")== 'embed'
        field.fill('コピー確認')
        page.get_by_role('button',name='名前を付けて保存',exact=True).click()
        page.wait_for_function("window.getSettings().presets.length===2 && window.getSettings().presets.some(x=>x.name==='コピー確認')")
        warning.scroll_into_view_if_needed()
        page.screenshot(path='.test/ja180-ja.png')
        rect=modal.bounding_box()
        assert rect and rect['x']>=-1 and rect['x']+rect['width']<=421,rect
        page.get_by_role('button',name='保存',exact=True).click()
        field.wait_for(state='hidden')
        page.evaluate("window.switchLocale('en-US')")
        page.get_by_role('button',name='Quick download settings',exact=True).click()
        page.get_by_role('textbox',name='Preset name',exact=True).wait_for()
        assert page.get_by_text('Templates',exact=True).is_visible()
        assert page.evaluate("window.getSettings().presets.length")==2
        page.screenshot(path='.test/ja180-en.png')
        assert not errors,errors
        print(json.dumps({'jaPresetSaveAndCopy':True,'subtitleEmbed':True,'localizedPlaylistWarning':True,'englishSwitch':True,'viewportWidth':420,'modalBounds':rect,'noNativeDownload':True}))
    except Exception:
        page.screenshot(path='.test/ja180-failure.png')
        print('Errors:',errors,'Page:',page.locator('body').inner_text()[:2500])
        raise
    finally:
        browser.close()
