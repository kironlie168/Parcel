import app as p, engine, tempfile
from pathlib import Path

temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
p.DATA = engine.DATA = Path(temp.name)
q = p.QApplication([])
q.setStyle("Fusion")
q.setStyleSheet(p.theme())
a = p.App()
a.resize(1200, 805)
a.show()
q.processEvents()
a.grab().save(str(p.DATA / "preview.png"))
assert a.lean_mode() and not a.kinds.button(1).isEnabled()


with a.db:
    for state in ("无结果", "待复查"):
        a.db.execute(
            "INSERT INTO tasks(area,kind,key,page,state) VALUES(?,'搜索',?,1,?)",
            (a.area(), state, state),
        )
for state in ("无结果", "待复查"):
    a.filters.setCurrentText(state)
    assert a.table.rowCount() == 1 and a.table.item(0, 0).text() == state
a.filters.setCurrentIndex(0)
assert a.table.rowCount() == 2


def save_pool():
    d = q.activeModalWidget()
    assert (
        d.findChild(p.QLineEdit, "poolUrl").text()
        == "http://172.16.100.17:8899/api/receive"
    )
    auto = d.findChild(p.QCheckBox, "poolAuto")
    assert not auto.isChecked()
    auto.click()
    next(b for b in d.findChildren(p.QPushButton) if b.text() == "保存设置").click()


p.QTimer.singleShot(80, save_pool)
a.pool_btn.click()
assert "自动" in a.pool_btn.text()


def toggle_assist():
    d = q.activeModalWidget()
    for name in ("free_fr", "bestsellers", "seller_assist", "autoRecover"):
        d.findChild(p.QCheckBox, name).click()
    adapt = d.findChild(p.QCheckBox, "adaptiveDelivery")
    assert adapt.isEnabled() == d.findChild(p.QCheckBox, "seller_assist").isChecked()
    assert d.height() < 700
    next(b for b in d.findChildren(p.QPushButton) if b.text() == "保存设置").click()


for direct in (True, False):
    p.QTimer.singleShot(80, toggle_assist)
    a.options()
    assert (
        a.direct() == direct
        and a.cfg["free_fr"] != direct
        and a.cfg["bestsellers"] != direct
    )
    assert a.cfg["auto_recover"] != direct
    assert ("直采" in a.note.text()) == direct
    assert ("自动" in a.pool_btn.text()) != direct
a.mode.setCurrentText("搜索和详情")
a.edit.setPlainText("casque audio\ncasque audio\nchaise")
a.add()
assert a.table.rowCount() == 2
a.kinds.button(1).click()
a.edit.setPlainText("B077BDWKPV")
a.add()
assert a.table.rowCount() == 3
for selector in [a.mode, a.profile, a.limit, a.site, a.filters]:
    selector.showPopup()
    q.processEvents()
    view = selector.view()
    rows = [
        view.visualRect(selector.model().index(i, 0)) for i in range(selector.count())
    ]
    assert all(r.height() >= 32 for r in rows)
    assert all(x.bottom() < y.top() for x, y in zip(rows, rows[1:]))
    selector.hidePopup()
a.limit.setCurrentIndex(0)
a.pick_limit(0)
assert a.cfg["limit"] == "0"
a.nav.button(1).click()
assert a.table.rowCount() == 1
a.nav.button(2).click()
a.nav.button(0).click()
a.profile.setCurrentIndex(1)
a.persist()
assert a.cfg["profile"] == "Profile 1"
a.resize(960, 650)
q.processEvents()
a.grab().save(str(p.DATA / "small.png"))


def toggle_pages():
    d = q.activeModalWidget()
    check = d.findChild(p.QCheckBox, "allKeywordPages")
    check.click()
    d.grab().save(str(p.DATA / "pages.png"))
    next(b for b in d.findChildren(p.QPushButton) if b.text() == "保存设置").click()


for expected in ("0", "1"):
    p.QTimer.singleShot(80, toggle_pages)
    a.options()
    assert a.cfg["pages"] == expected
from PySide6.QtTest import QTest


def answer(text):
    box = q.activeModalWidget()
    next(b for b in box.buttons() if b.text() == text).click()


a.table.selectAll()
q.processEvents()
assert a.remove_btn.isEnabled()
p.QTimer.singleShot(80, lambda: answer("取消"))
a.remove_btn.click()
assert a.table.rowCount() == 3
a.table.setFocus()
q.processEvents()
p.QTimer.singleShot(80, lambda: answer("确认删除"))
QTest.keyClick(a.table, p.Qt.Key_Delete)
assert a.table.rowCount() == 0 and a.undo_btn.isVisible()
assert a.db.execute("SELECT COUNT(*) FROM tags").fetchone()[0] == 0
a.undo_btn.click()
assert (
    a.table.rowCount() == 3
    and a.db.execute("SELECT COUNT(*) FROM tags").fetchone()[0] == 1
)
a.find.setText("chaise")
a.table.selectRow(0)
a.setbusy(True)
a.delete_selected()
assert a.table.rowCount() == 1
a.setbusy(False)
p.QTimer.singleShot(80, lambda: answer("确认删除"))
a.remove_btn.click()
a.find.clear()
assert a.table.rowCount() == 2
a.undo_btn.click()
assert a.table.rowCount() == 3
a.close()
