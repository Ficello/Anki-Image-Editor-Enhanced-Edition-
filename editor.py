# Copyright (C) BlueGreenMagick 2020-2022 <https://github.com/BlueGreenMagick>
# Copyright (C) Shigeyuki 2025 <http://patreon.com/Shigeyuki>
# License: GNU AGPL version 3 or later <http://www.gnu.org/licenses/agpl.html>

import os
import json
from pathlib import Path
from urllib.parse import unquote
from typing import Any

import anki
from anki.hooks import addHook
from aqt import mw
from aqt.editor import EditorWebView, Editor
import aqt.editor
EDITOR_CLASSES = (Editor, getattr(aqt.editor, "NewEditor", Editor))
WEBVIEW_CLASSES = (EditorWebView, getattr(aqt.editor, "NewEditorWebView", EditorWebView))
from aqt.utils import tooltip
from aqt.qt import QMenu, QT_VERSION_STR
from aqt import gui_hooks
from aqt.webview import WebContent

from .annotation import AnnotateDialog
from .cropper_dialog import CropDialog
from .utils import get_config
from .i18n import tr

ADDON_PACKAGE = mw.addonManager.addonFromModule(__name__) or "Image_Editor_Enhanced"
ICONS_PATH = os.path.join(os.path.dirname(__file__), "icons")
QT6 = QT_VERSION_STR.split(".")[0] == "6"
_EDITOR_JS_CACHE: str | None = None
_ACTIVE_SHORTCUT: str | None = None


def _get_active_shortcut() -> str:
    if _ACTIVE_SHORTCUT is not None:
        return _ACTIVE_SHORTCUT
    return get_config("shortcut_editor", notexist="Ctrl+Shift+I") or "Ctrl+Shift+I"


def _get_editor_js_source() -> str:
    global _EDITOR_JS_CACHE
    if _EDITOR_JS_CACHE is None:
        js_path = os.path.join(os.path.dirname(__file__), "web", "editor.js")
        with open(js_path, "r", encoding="utf-8") as fp:
            _EDITOR_JS_CACHE = fp.read()
    return _EDITOR_JS_CACHE


def _build_inject_js() -> str:
    action_label = json.dumps(tr("edit_image_menu"))
    active_shortcut = json.dumps(_get_active_shortcut())
    js_source = _get_editor_js_source()
    return (
        f"if (!window.addonAnno) {{\n{js_source}\n}}\n"
        f"if (window.addonAnno) {{ addonAnno.actionBtnTitle = {action_label}; addonAnno.shortcut = {active_shortcut}; addonAnno.addListener(); }}"
    )


def inject_editor_js(editor: Editor):
    if not editor or not getattr(editor, "web", None):
        return
    editor.web.eval(_build_inject_js())


def open_annotate_window(editor: Editor, name="", path="", src="", create_new=False, data_url="", skip_crop_init=False):
    mw.annodial = AnnotateDialog(
        editor, name=name, path=path, src=src, create_new=create_new, data_url=data_url, skip_crop_init=skip_crop_init
    )


def open_crop_window(editor: Editor, name="", path="", src=""):
    mw.cropdial = CropDialog(
        editor, name=name, path=path, src=src
    )


def _resolve_image_source(raw_src: str) -> tuple[str, str, bool]:
    """Resolve raw img src into (image_name, local_path_str, is_external)."""
    raw_src = (raw_src or "").strip()
    if raw_src.startswith("data:image/"):
        return ("", "", True)

    clean_src = raw_src.split("#")[0].split("?")[0]
    if "/" in clean_src:
        image_name = clean_src.split("/")[-1]
    elif "\\" in clean_src:
        image_name = clean_src.split("\\")[-1]
    else:
        image_name = clean_src

    is_http = raw_src.startswith(("http://", "https://"))
    is_local_anki_url = raw_src.startswith(("http://127.0.0.1:", "http://localhost:"))

    if (not is_http or is_local_anki_url) and image_name:
        media_dir = Path(mw.col.media.dir())
        cand = media_dir / image_name
        if cand.is_file():
            return (image_name, str(cand), False)
        unquoted = unquote(image_name)
        if unquoted != image_name:
            cand_unquoted = media_dir / unquoted
            if cand_unquoted.is_file():
                return (unquoted, str(cand_unquoted), False)

    return (image_name, "", is_http)


def handle_open_image(editor: Editor, raw_src: str):
    image_name, path_str, is_external = _resolve_image_source(raw_src)

    if path_str or is_external:
        open_crop_window(editor, name=image_name, path=path_str, src=raw_src)
    else:
        tooltip(tr("err_image_not_found", name=image_name), parent=editor.widget)


def add_context_menu_action(wv: EditorWebView, m: QMenu):
    for act in m.actions():
        if act.data() == "image_editor_crop":
            return

    if QT6:
        context_data = wv.lastContextMenuRequest()
    else:
        context_data = wv.page().contextMenuData()
    url = context_data.mediaUrl()
    raw_url_str = url.toString() if url.isValid() else ""
    image_name = url.fileName() if url.isValid() else ""

    image_path = Path(mw.col.media.dir()) / image_name if image_name else None
    is_local = image_path and image_path.is_file()
    is_external = raw_url_str.startswith("http://") or raw_url_str.startswith("https://")

    if url.isValid() and (is_local or is_external):
        path_str = str(image_path) if is_local else ""

        edit_act = m.addAction(tr("edit_image_menu"))
        edit_act.setData("image_editor_crop")
        edit_act.triggered.connect(
            lambda _, path=path_str, nm=image_name, src=raw_url_str: open_crop_window(
                wv.editor, name=nm, path=path, src=src
            )
        )


def on_webview_context_menu(wv: Any, m: QMenu):
    if not isinstance(wv, WEBVIEW_CLASSES) or isinstance(wv, EditorWebView):
        return
    if not getattr(wv, "editor", None):
        return
    add_context_menu_action(wv, m)


def handle_webview_message(handled: tuple[bool, Any], message: str, context: Any) -> tuple[bool, Any]:
    if message == "addonAnno_editSelected":
        editor = None
        if isinstance(context, EDITOR_CLASSES):
            editor = context
        elif isinstance(context, WEBVIEW_CLASSES):
            editor = getattr(context, "editor", None)
        if editor:
            on_toolbar_button_clicked(editor)
            return (True, None)

    if message.startswith("addonAnno_cropImage:") or message.startswith("addonAnno_editImage:"):
        is_full_draw = message.startswith("addonAnno_editImage:")
        prefix_len = len("addonAnno_editImage:") if is_full_draw else len("addonAnno_cropImage:")
        raw_src = unquote(message[prefix_len:])

        image_name, path_str, is_external = _resolve_image_source(raw_src)

        editor = None
        if isinstance(context, EDITOR_CLASSES):
            editor = context
        elif isinstance(context, WEBVIEW_CLASSES):
            editor = getattr(context, "editor", None)
        elif hasattr(context, "editor") and isinstance(context.editor, EDITOR_CLASSES):
            editor = context.editor
        elif hasattr(mw, "app"):
            for widget in mw.app.topLevelWidgets():
                if hasattr(widget, "editor") and isinstance(widget.editor, EDITOR_CLASSES):
                    editor = widget.editor
                    break

        if not editor:
            return handled

        if path_str or is_external:
            if is_full_draw:
                open_annotate_window(editor, name=image_name, path=path_str, src=raw_src)
            else:
                open_crop_window(editor, name=image_name, path=path_str, src=raw_src)
            return (True, None)
        else:
            tooltip(tr("err_image_not_found", name=image_name), parent=editor.widget)
            return (True, None)

    return handled


def insert_js(web_content: "WebContent", context):
    if not isinstance(context, EDITOR_CLASSES):
        return
    web_content.js.append(f"/_addons/{ADDON_PACKAGE}/web/editor.js")


def on_toolbar_button_clicked(editor: Editor):
    def callback(selected_src):
        if selected_src:
            handle_open_image(editor, selected_src)
        else:
            open_annotate_window(editor, create_new=True)

    js_expr = (
        f"(function() {{\n{_build_inject_js()}\n"
        "return window.addonAnno ? window.addonAnno.getSelectedImageSrc() : null;\n})()"
    )
    editor.web.evalWithCallback(js_expr, callback)


def setup_editor_buttons(btns, editor: "Editor"):
    global _ACTIVE_SHORTCUT
    hotkey = get_config("shortcut_editor", notexist="Ctrl+Shift+I")
    broker = getattr(mw, "shortcut_broker", None)
    if broker and hasattr(broker, "claim"):
        try:
            hotkey = broker.claim(
                action_id="image_editor.edit",
                label=tr("toolbar_tooltip"),
                scope="editor",
                preferred=[hotkey, "Ctrl+Shift+I", "Ctrl+Alt+I", "F10"],
                addon_id=ADDON_PACKAGE,
                addon_name="Image Editor Enhanced"
            )
        except Exception:
            pass
    _ACTIVE_SHORTCUT = hotkey or ""
    tip_text = f"{tr('addon_name')} ({hotkey})" if hotkey else tr("addon_name")
    icon = os.path.join(ICONS_PATH, "draw.svg")
    b = editor.addButton(icon, "Image Editor",
                         lambda o=editor: on_toolbar_button_clicked(o),
                         tip=tip_text,
                         keys=hotkey, disables=True)
    btns.append(b)
    return btns


def on_editor_note_load(js: str, note: anki.notes.Note, editor: Editor):
    action_label = tr("edit_image_menu")
    active_shortcut = json.dumps(_get_active_shortcut())
    js += f"\nif (window.addonAnno) {{ addonAnno.actionBtnTitle = {json.dumps(action_label)}; addonAnno.shortcut = {active_shortcut}; addonAnno.addListener(); }}"
    return js


def on_config():
    from .settings_dialog import open_settings_dialog
    open_settings_dialog()


def register_with_shared_menu():
    try:
        if hasattr(mw, "_edn_registered_modules"):
            if "image_editor" not in mw._edn_registered_modules:
                mw._edn_registered_modules["image_editor"] = {
                    "name": "Image Editor Enhanced",
                    "description": "Éditeur, recadreur et annotateur d'illustrations médicales"
                }
    except Exception:
        pass


def on_editor_did_init(editor: Editor):
    inject_editor_js(editor)


def on_editor_did_load_note(editor: Editor):
    inject_editor_js(editor)


register_with_shared_menu()
mw.addonManager.setWebExports(__name__, r"web/editor.js")
mw.addonManager.setConfigAction(__name__, on_config)
addHook("EditorWebView.contextMenuEvent", add_context_menu_action)
gui_hooks.editor_did_init_buttons.append(setup_editor_buttons)
gui_hooks.editor_did_init.append(on_editor_did_init)
gui_hooks.editor_did_load_note.append(on_editor_did_load_note)
gui_hooks.webview_will_show_context_menu.append(on_webview_context_menu)
gui_hooks.webview_will_set_content.append(insert_js)
gui_hooks.editor_will_load_note.append(on_editor_note_load)
gui_hooks.webview_did_receive_js_message.append(handle_webview_message)
