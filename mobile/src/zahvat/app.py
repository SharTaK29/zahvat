"""Android build: the phone runs the same game server as the PC version and shows the host remote.
Friends open the player page in their browsers by scanning the QR from the remote."""
import os
import shutil
import tempfile
import threading
from pathlib import Path

import toga
from toga.style import Pack


def wifi_ip():
    """LAN address other phones can reach: Wi-Fi or this phone's own hotspot, never mobile data."""
    try:
        from java.net import NetworkInterface
        from java.util import Collections
        interfaces = Collections.list(NetworkInterface.getNetworkInterfaces()).toArray()
    except Exception:
        return None  # server.lan_ip() is the fallback
    preferred, fallback = None, None
    for ni in interfaces:
        if not ni.isUp() or ni.isLoopback():
            continue
        for addr in Collections.list(ni.getInetAddresses()).toArray():
            ip = addr.getHostAddress()
            if "." not in ip or not addr.isSiteLocalAddress():
                continue
            if ni.getName().startswith(("wlan", "swlan", "ap", "softap")):
                preferred = preferred or ip
            fallback = fallback or ip
    return preferred or fallback


class Zahvat(toga.App):
    def startup(self):
        packs = Path(self.paths.data) / "packs"
        if not packs.exists():  # first launch: copy the bundled packs where they can be changed
            seed = Path(__file__).resolve().parent.parent / "seed_packs"
            shutil.copytree(seed, packs)
        os.environ["ZAHVAT_PACKS"] = str(packs)
        import server  # reads ZAHVAT_PACKS at import time

        self.server = server
        server.PICK_PACK = lambda: self.loop.call_soon_threadsafe(self.pick_pack)  # called from a server thread
        urls = server.serve(ip=wifi_ip())
        self.main_window = toga.MainWindow()
        self.main_window.content = toga.WebView(url=urls["local_host"], style=Pack(flex=1))
        try:  # the phone is the server: it must not fall asleep mid-game
            from android.view import WindowManager
            self._impl.native.getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        except Exception:
            pass
        self.main_window.show()

    def pick_pack(self):
        """System file picker (Downloads, Telegram, Drive…) -> import the chosen .zip as a pack."""
        from android.content import Intent
        intent = Intent(Intent.ACTION_OPEN_DOCUMENT)
        intent.addCategory(Intent.CATEGORY_OPENABLE)
        intent.setType("*/*")  # zips come labelled zip, x-zip-compressed or octet-stream; the server checks the file
        self._impl.start_activity(intent, on_complete=self.pack_picked)

    def pack_picked(self, result, data):
        if result != -1 or data is None:  # -1 is Activity.RESULT_OK; anything else means the user backed out
            return
        uri = data.getData()
        resolver = self._impl.native.getContentResolver()
        name = "Новый пак.zip"
        try:
            from android.provider import OpenableColumns
            c = resolver.query(uri, None, None, None, None)
            if c is not None:
                if c.moveToFirst():
                    name = c.getString(c.getColumnIndex(OpenableColumns.DISPLAY_NAME)) or name
                c.close()
        except Exception:
            pass
        fd = resolver.openFileDescriptor(uri, "r").detachFd()
        threading.Thread(target=self.import_pack, args=(fd, name), daemon=True).start()

    def import_pack(self, fd, name):
        server = self.server
        try:
            with os.fdopen(fd, "rb") as src, tempfile.TemporaryFile() as f:
                shutil.copyfileobj(src, f, 1 << 20)  # the provider may hand out a pipe: zip needs a seekable file
                server.add_pack(f, name)
        except Exception as e:
            with server.G.lock:
                server.G.notice, server.G.v = f"Не удалось добавить пак: {e}", server.G.v + 1


def main():
    return Zahvat("Захват", "local.partygame.zahvat")
