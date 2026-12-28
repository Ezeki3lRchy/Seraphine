"""The saved accounts, with a stand-in for Windows' encryption and made-up logins only."""
import json
import logging
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.common import platform
from app.lol import accounts
from app.lol.accounts import AccountError, AccountStore, Login

FIRST = "11111111-1111-4111-8111-111111111111"
SECOND = "22222222-2222-4222-8222-222222222222"


class FakeProtection:
    """Reversible and unreadable; refuses another user's data or another purpose, as DPAPI does."""

    def __init__(self):
        self.user = b"user one"

    def protect(self, data, purpose):
        return self._turn(self.user + b"|" + purpose.encode() + b"|" + data)

    def unprotect(self, data, purpose):
        begin = self.user + b"|" + purpose.encode() + b"|"
        plain = self._turn(data)
        if not plain.startswith(begin):
            raise OSError("not yours")
        return plain[len(begin):]

    @staticmethod
    def _turn(data):
        return bytes(b ^ 0x5A for b in data)


def fakeProtection(case):
    fake = FakeProtection()
    case.enterContext(patch.multiple(platform, protect=fake.protect, unprotect=fake.unprotect))
    return fake


class AccountStoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.protection = fakeProtection(self)
        self.store = AccountStore(self.folder)

    def refused(self, code, action, *args, **kwargs):
        with self.assertRaises(AccountError) as caught:
            action(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)

    def onDisk(self):
        return b"".join(p.read_bytes() for p in self.folder.rglob("*") if p.is_file())

    def test_a_login_survives_a_restart_and_is_unreadable_on_disk(self):
        login = Login(" some.user ", "pä ss\"\\ 密码 ")
        entry = self.store.add(login)
        saved = AccountStore(self.folder).login(entry)
        self.assertEqual((saved.username, saved.password), ("some.user", login.password))
        self.assertNotIn(b"some.user", self.onDisk())
        self.assertNotIn(b"ss", self.onDisk().replace(b"accounts", b""))
        self.assertNotIn("some.user", repr(login))
        self.assertNotIn("ss", repr(Login("", "ss")))

    def test_what_is_refused(self):
        self.refused("empty", self.store.add)
        self.refused("empty", self.store.add, Login(" ", "x"))
        self.refused("empty", self.store.add, Login("x", ""))
        first = self.store.add(Login("One", "x"), puuid=FIRST)
        self.refused("same-name", self.store.add, Login("oNE", "y"))
        self.refused("same-account", self.store.add, puuid=FIRST)
        second = self.store.add(Login("two", "x"))
        self.refused("same-name", self.store.setLogin, second, Login("one", "x"))
        self.refused("same-account", self.store.identify, second, FIRST)
        self.store.setLogin(first, Login("one", "new"))
        self.assertEqual(self.store.login(first).password, "new")
        with patch.object(accounts, "MAX_ACCOUNTS", 2):
            self.refused("full", self.store.add, Login("three", "x"))

    def test_another_windows_user_can_read_neither_login_nor_sign_in(self):
        entry = self.store.add(Login("one", "x"))
        self.store.saveSession(entry, b"token")
        self.assertEqual(self.store.session(entry), b"token")
        self.assertNotIn(b"token", self.onDisk())
        self.protection.user = b"user two"
        self.refused("locked", self.store.login, entry)
        self.assertIsNone(self.store.session(entry))
        # it can be entered again
        self.store.setLogin(entry, Login("one", "y"))
        self.assertEqual(self.store.login(entry).password, "y")

    def test_a_login_is_bound_to_its_entry(self):
        first, second = self.store.add(Login("one", "x")), self.store.add(Login("two", "y"))
        path = self.folder / "accounts.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["accounts"][1]["login"] = data["accounts"][0]["login"]
        path.write_text(json.dumps(data), encoding="utf-8")
        store = AccountStore(self.folder)
        self.assertEqual(store.login(first).username, "one")
        self.refused("locked", store.login, second)

    def test_removing_deletes_everything_of_the_account(self):
        entry, other = self.store.add(Login("one", "x")), self.store.add(Login("two", "x"))
        self.store.saveSession(entry, b"token")
        self.store.remove(entry)
        self.assertEqual([a["id"] for a in self.store.entries()], [other])
        self.assertEqual(list((self.folder / "accounts").iterdir()), [])
        self.store.saveSession(entry, b"late")  # a switch that ends after it
        self.assertFalse(self.store.hasSession(entry))
        # after a damaged list too: its backup and the sign-ins of its entries
        self.store.saveSession(other, b"token")
        (self.folder / "accounts.json").write_text("{", encoding="utf-8")
        again, kept = self.store.add(Login("two", "x")), self.store.add(Login("three", "x"))
        self.store.saveSession(kept, b"token")
        (self.folder / "accounts" / f"{again}.bin.tmp").write_bytes(b"part")
        self.store.remove(again)
        self.assertCountEqual([p.name for p in self.folder.rglob("*") if p.is_file()],
                              ["accounts.json", f"{kept}.bin"])

    def test_refresh_keeps_what_is_not_known(self):
        entry = self.store.add(puuid=FIRST, name="Name", tag="NA1")
        self.assertTrue(self.store.refresh(FIRST, icon=7, rank=("GOLD", "II")))
        self.assertFalse(self.store.refresh(FIRST, icon=7, rank=("GOLD", "II")))
        self.assertFalse(self.store.refresh(SECOND, icon=9))
        self.assertTrue(self.store.refresh(FIRST, name="New", tag="EUW", rank=()))
        account = AccountStore(self.folder).find(entry)
        self.assertEqual([account[k] for k in ("name", "tag", "icon", "rank")],
                         ["New", "EUW", 7, []])

    def test_a_damaged_file_is_kept_aside(self):
        (self.folder / "accounts.json").write_text("{", encoding="utf-8")
        self.assertEqual(self.store.entries(), [])
        self.assertEqual(len(list(self.folder.glob("accounts.json.*.bak"))), 1)
        (self.folder / "accounts.json").write_text(
            json.dumps({"accounts": [1, {"id": "../../x"}, {"id": "a" * 32}]}), encoding="utf-8")
        self.assertEqual([a["id"] for a in AccountStore(self.folder).entries()], ["a" * 32])

    def test_a_failed_write_changes_nothing(self):
        entry = self.store.add(Login("one", "x"))
        with patch.object(accounts, "FILE_TIMEOUT", 0.05), \
                patch.object(accounts.os, "replace", side_effect=PermissionError):
            for action in (lambda: self.store.add(Login("two", "x")),
                           lambda: self.store.saveSession(entry, b"token"),
                           lambda: self.store.remove(entry)):
                with self.assertRaises(PermissionError):
                    action()
        self.assertEqual(len(self.store.entries()), 1)
        self.assertEqual([p.name for p in self.folder.rglob("*") if p.is_file()], ["accounts.json"])

    def test_a_file_that_another_program_holds_for_a_moment(self):
        entry = self.store.add(Login("one", "x"))
        self.store.saveSession(entry, b"token")

        def held(target, name, action):
            """What `action` returns while the first two calls of `name` are refused"""
            real, refusals = getattr(target, name), [PermissionError, PermissionError]

            def call(*args, **kwargs):
                if refusals:
                    raise refusals.pop()
                return real(*args, **kwargs)

            with patch.object(target, name, call):
                result = action()
            self.assertEqual(refusals, [])
            return result

        held(accounts.os, "replace", lambda: self.store.used(entry, now=5))
        self.assertEqual(held(Path, "read_bytes", self.store.entries)[0]["lastUsed"], 5)
        self.assertEqual(held(Path, "read_bytes", lambda: self.store.session(entry)), b"token")
        held(Path, "unlink", lambda: self.store.dropSession(entry))
        self.assertFalse(self.store.hasSession(entry))
        (self.folder / "accounts.json").write_text("{", encoding="utf-8")
        self.assertEqual(held(accounts.os, "replace", self.store.entries), [])

    def test_removing_can_be_tried_again(self):
        entry, other = self.store.add(Login("one", "x")), self.store.add(Login("two", "x"))
        for owner in (entry, other):
            self.store.saveSession(owner, b"token")
        with patch.object(accounts, "FILE_TIMEOUT", 0.05), \
                patch.object(Path, "unlink", side_effect=PermissionError), \
                self.assertRaises(PermissionError):
            self.store.remove(entry)
        self.assertIsNotNone(self.store.find(entry))
        (self.folder / "accounts" / "folder").mkdir()  # not Seraphine's: no reason to fail
        self.store.remove(entry)
        self.assertFalse(self.store.hasSession(entry))
        # gone already, for example removed in a second window
        self.refused("gone", self.store.remove, entry)
        self.refused("gone", self.store.setLogin, entry, Login("one", "x"))
        # a list that is damaged at that moment costs nobody else's data
        (self.folder / "accounts.json").write_text("{", encoding="utf-8")
        self.refused("gone", self.store.remove, other)
        self.assertEqual(len(list(self.folder.glob("accounts.json.*.bak"))), 1)
        self.assertTrue(self.store.hasSession(other))

    def test_two_seraphine_windows_keep_each_others_accounts(self):
        first = self.store.add(Login("one", "x"))
        other = AccountStore(self.folder)
        self.assertEqual(len(other.entries()), 1)
        second = self.store.add(Login("two", "y"))
        other.used(first, now=5)
        self.assertEqual(self.store.login(second).password, "y")
        self.assertEqual(self.store.find(first)["lastUsed"], 5)

    def test_another_user_name_is_another_account(self):
        entry = self.store.add(Login("one", "x"))

        def signedIn():
            self.store.identify(entry, FIRST, "Name", "NA1")
            self.store.refresh(FIRST, icon=7, rank=("GOLD", "II"))
            self.store.used(entry, now=5)
            self.store.saveSession(entry, b"token")

        signedIn()
        before = self.store.find(entry)
        self.store.setLogin(entry, Login("ONE ", "new"))  # only the password
        after = self.store.find(entry)
        self.assertEqual({**after, "login": None}, {**before, "login": None})
        self.assertEqual(self.store.session(entry), b"token")
        for user in (b"user one", b"user two"):  # readable, and saved on another PC
            self.protection.user = user
            self.store.setLogin(entry, Login("two" + user.decode(), "y"))
            after = self.store.find(entry)
            self.assertEqual([after[k] for k in ("puuid", "name", "tag", "icon", "rank", "lastUsed")],
                             [None, "", "", None, None, 0])
            self.assertFalse(self.store.hasSession(entry))
            signedIn()
        # an account that was signed in when it was added gets its first login
        taken = self.store.add(puuid=SECOND, name="Taken", tag="NA1")
        self.store.saveSession(taken, b"token")
        self.store.setLogin(taken, Login("three", "z"))
        self.assertEqual(self.store.find(taken)["puuid"], SECOND)
        self.assertTrue(self.store.hasSession(taken))


class ProtectionTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "Windows' own encryption")
    def test_windows_encrypts_for_one_purpose(self):
        sealed = platform.protect("pässword".encode(), "one")
        self.assertNotIn(b"ssword", sealed)
        self.assertEqual(platform.unprotect(sealed, "one"), "pässword".encode())
        for data, purpose in ((sealed, "two"), (sealed[:-4] + b"abcd", "one"), (b"", "one")):
            with self.assertRaises(OSError):
                platform.unprotect(data, purpose)

    @unittest.skipIf(sys.platform == "win32", "elsewhere there is none")
    def test_nothing_is_saved_in_the_clear_elsewhere(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(OSError):
                AccountStore(folder).add(Login("one", "x"))
            self.assertEqual(os.listdir(folder), [])


if __name__ == "__main__":
    logging.disable()
    unittest.main()
