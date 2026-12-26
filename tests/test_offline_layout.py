"""The texts shown while no League client is connected, on a page narrower than the smallest
window gives them and in the five languages: the Career page's two hints with the Retry
button (the first hint has it after a failed load from OP.GG, whose bar is read too), its
search bar with the region box, the source line with the link to OP.GG under the header of
a player shown from OP.GG, the line under the match list for games that could not be shown,
and the line on the Start page.

OP.GG, the static data and the client are the stand-ins of tests/test_career_opgg.py
(OpggPageCase); no request is made.
"""
import re
import types

from PySide6.QtCore import QPoint, QRect, QSize
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import QApplication, QLabel, QStyle, QStyleOptionFrame

from app.components import career_widgets
from app.lol import opgg_source
from app.lol.static_source import StaticDataError
from app.view import career_interface
from app.view.start_interface import StartInterface
from tests.layout_case import LOCALES, PAGE_WIDTH, LayoutTestCase
from tests.test_career_opgg import FIRST_HINT, RETRY_HINT, OpggPageCase, run
from tests.test_opgg_source import PLAYER

PAGE_SIZE = QSize(PAGE_WIDTH, 720)  # the size LayoutTestCase.show gives a page
UPDATED = 1798096463  # the profile fixture's update time, in seconds
# ages of OP.GG's data that give every form of the age text
AGES = (0, 59 * 60, 23 * 3600, 86400, 364 * 86400)
START_LINE = "With the client closed you can still look up players on the Career page."
FAILED_LOAD = ("Could not load this player from OP.GG. "
               "Check the network connection, then press Retry.")


class OfflineLayoutTest(LayoutTestCase, OpggPageCase):

    def inEachLanguage(self, check):
        """runs check(code) once per language, with that language's catalog installed"""
        for code in LOCALES:
            with self.subTest(language=code), self.translated(code):
                check(code)

    def careerPage(self):
        """a Career page built in the installed language, in the state MainWindow gives it
        while no client is connected"""
        page = career_interface.CareerInterface()
        page.searchBar.setClientConnected(False)
        page.showOfflineHome()
        self.show(page, PAGE_WIDTH)
        return page

    def settle(self, page):
        """a text that changed is laid out again; the page needs no more room than it has"""
        self.app.processEvents()
        self.assertEqual(page.size(), PAGE_SIZE)

    def placed(self, page, widget):
        """the widget's rectangle in the page, which must lie inside the page"""
        self.assertTrue(widget.isVisible(), widget.objectName())
        rect = QRect(widget.mapTo(page, QPoint()), widget.size())
        self.assertTrue(page.rect().contains(rect), (widget.objectName(), rect))
        return rect

    def assertWrappedTextFits(self, page, label):
        self.placed(page, label)
        self.assertTrue(label.wordWrap())
        self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))

    def assertFitsItsText(self, page, widget):
        """a button or a one-line label is at least as wide and high as its text needs"""
        self.placed(page, widget)
        self.assertGreaterEqual(widget.width(), widget.sizeHint().width())
        self.assertGreaterEqual(widget.height(), widget.sizeHint().height())

    def assertTranslated(self, code, text, source):
        self.assertEqual(text == source, code == "en_US", (code, text))

    def test_first_hint_and_search_bar(self):
        def check(code):
            page = self.careerPage()
            self.settle(page)
            self.assertTranslated(code, page.hintLabel.text(), FIRST_HINT)
            self.assertWrappedTextFits(page, page.hintLabel)
            self.assertTrue(page.retryButton.isHidden())

            bar = page.searchBar
            edit, box = bar.searchLineEdit, bar.regionBox
            self.assertTranslated(code, box.text(), "Region")
            self.assertFitsItsText(page, box)
            self.assertTranslated(code, edit.placeholderText(), "Riot ID as name#tag")
            option = QStyleOptionFrame()
            edit.initStyleOption(option)
            margins = edit.textMargins()
            room = (edit.style().subElementRect(QStyle.SE_LineEditContents, option, edit).width()
                    - margins.left() - margins.right())
            self.assertLess(edit.fontMetrics().horizontalAdvance(edit.placeholderText()), room)
            self.assertLess(self.placed(page, edit).right(), self.placed(page, box).left())
            # a chosen region is not wider than the box either
            for region in opgg_source.LOOKUP_REGIONS:
                box.setCurrentText(region.upper())
                self.settle(page)
                self.assertEqual(box.text(), region.upper())
                self.assertFitsItsText(page, box)

        self.inEachLanguage(check)

    def test_retry_hint_and_button(self):
        self.ensureLoaded.side_effect = StaticDataError('TimeoutError')

        def check(code):
            page = self.careerPage()
            self.assertIs(run(page.updateInterface(puuid=PLAYER)), True)
            self.settle(page)
            self.assertTranslated(code, page.hintLabel.text(), RETRY_HINT)
            self.assertWrappedTextFits(page, page.hintLabel)
            self.assertTranslated(code, page.retryButton.text(), "Retry")
            self.assertFitsItsText(page, page.retryButton)
            self.assertLess(self.placed(page, page.hintLabel).bottom(),
                            self.placed(page, page.retryButton).top())

        self.inEachLanguage(check)

    def test_first_hint_with_the_retry_button_after_a_failed_load(self):
        self.opgg.failure[opgg_source.PROFILE_TOOL] = 503

        def check(code):
            self.bars.reset_mock()
            page = self.careerPage()
            self.assertIs(run(page.updateInterface(puuid=PLAYER)), True)
            self.settle(page)
            title, content = self.bar()
            self.assertTranslated(code, title, "OP.GG request failed")
            self.assertTranslated(code, content, FAILED_LOAD)
            self.assertTranslated(code, page.hintLabel.text(), FIRST_HINT)
            self.assertWrappedTextFits(page, page.hintLabel)
            self.assertTranslated(code, page.retryButton.text(), "Retry")
            self.assertFitsItsText(page, page.retryButton)
            self.assertLess(self.placed(page, page.hintLabel).bottom(),
                            self.placed(page, page.retryButton).top())

        self.inEachLanguage(check)

    def test_source_line_and_link_to_opgg(self):
        clock = types.SimpleNamespace(time=lambda: UPDATED)
        self.patch(career_widgets, 'time', clock)

        def check(code):
            page = self.careerPage()
            self.assertIs(run(page.updateInterface(puuid=PLAYER)), True)
            self.assertTrue(page.isOpggPage())
            self.assertTranslated(code, page.opggButton.text(), "Open on OP.GG")
            texts = set()
            for age in AGES:
                clock.time = lambda age=age: UPDATED + age
                QApplication.sendEvent(page, QShowEvent())
                self.settle(page)
                texts.add(page.sourceLabel.text())
                self.assertIn("NA", page.sourceLabel.text())
                self.assertFitsItsText(page, page.sourceLabel)
                self.assertFitsItsText(page, page.opggButton)
                self.assertLess(self.placed(page, page.sourceLabel).right(),
                                self.placed(page, page.opggButton).left())
                # the line is under the name and above the view switch
                self.assertLess(self.placed(page, page.name).bottom(),
                                self.placed(page, page.sourceLabel).top())
                self.assertLess(self.placed(page, page.opggButton).bottom(),
                                self.placed(page, page.viewSwitch).top())
            self.assertEqual(len(texts), len(AGES))
            self.assertTranslated(
                code, page.sourceLabel.text(),
                "Data from OP.GG (NA), last updated there 364 days ago")

        self.inEachLanguage(check)

    def test_source_line_without_an_update_time(self):
        fetchPlayer = opgg_source.fetchPlayer

        async def withoutTime(*args, **kwargs):
            return dict(await fetchPlayer(*args, **kwargs), updatedAt=None)

        self.patch(opgg_source, 'fetchPlayer', withoutTime)

        def check(code):
            page = self.careerPage()
            self.assertIs(run(page.updateInterface(puuid=PLAYER)), True)
            self.settle(page)
            self.assertTranslated(code, page.sourceLabel.text(), "Data from OP.GG (NA)")
            self.assertFitsItsText(page, page.sourceLabel)
            self.assertFitsItsText(page, page.opggButton)
            self.assertLess(self.placed(page, page.sourceLabel).right(),
                            self.placed(page, page.opggButton).left())

        self.inEachLanguage(check)

    def test_line_for_games_that_could_not_be_shown(self):
        fetchPlayer = opgg_source.fetchPlayer
        skipped = {}

        async def withSkipped(*args, **kwargs):
            return dict(await fetchPlayer(*args, **kwargs), skipped=skipped['count'])

        self.patch(opgg_source, 'fetchPlayer', withSkipped)

        def check(code):
            for count in (1, 2, 20):
                skipped['count'] = count
                page = self.careerPage()
                self.assertIs(run(page.updateInterface(puuid=PLAYER)), True)
                self.settle(page)
                layout = page.gameInfoLayout
                widgets = [layout.itemAt(i).widget() for i in range(layout.count())]
                line, = [w for w in widgets if isinstance(w, QLabel)]
                self.assertTranslated(code, line.text(),
                                      f"Could not show {count} of the listed games.")
                self.assertEqual(re.findall(r"\d+", line.text()), [str(count)])
                self.assertTrue(line.isVisible())
                self.assertGreaterEqual(line.width(), line.sizeHint().width())
                self.assertGreaterEqual(line.height(), line.sizeHint().height())
                # the list scrolls up and down only: the line is not cut at its sides
                view = page.gameInfoArea.viewport()
                left = line.mapTo(view, QPoint()).x()
                self.assertGreaterEqual(left, 0)
                self.assertLessEqual(left + line.width(), view.width())
                # the line is under the last game of the list
                rows = [w for w in widgets if isinstance(w, career_widgets.CareerGameRow)]
                self.assertEqual(len(rows), 2)
                self.assertLess(rows[-1].geometry().bottom(), line.geometry().top())

        self.inEachLanguage(check)

    def test_start_page_line(self):
        def check(code):
            page = StartInterface()
            self.show(page, PAGE_WIDTH)
            self.settle(page)
            self.assertTranslated(code, page.offlineLabel.text(), START_LINE)
            self.assertWrappedTextFits(page, page.offlineLabel)
            # the line is under the folder row and takes nothing from the texts above it
            self.assertLess(self.placed(page, page.pathComboBox).bottom(),
                            self.placed(page, page.offlineLabel).top()
                            + page.offlineLabel.contentsMargins().top())
            self.assertGreaterEqual(page.label3.width(), page.label3.sizeHint().width())

        self.inEachLanguage(check)
