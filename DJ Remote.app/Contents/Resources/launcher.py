"""Small Mac pairing window; the bridge remains the same process boundary."""
import os, signal, subprocess, sys
from pathlib import Path
from ipaddress import ip_address, ip_network
from urllib.parse import urlsplit
from threading import Thread

TEXTS = {
    "title":          {"lt": "Telefonas kaip DJ pultas",
                        "en": "Phone as a DJ controller"},
    "hint":           {"lt": "Paleisk tik patikimame namų ar studijos Wi-Fi.",
                        "en": "Only run this on a trusted home or studio Wi-Fi network."},
    "connecting":     {"lt": "Jungiamasi…",
                        "en": "Connecting…"},
    "scan":           {"lt": "Nuskenuok telefonu tame pačiame Wi‑Fi tinkle.",
                        "en": "Scan with your phone on the same Wi‑Fi network."},
    "need_wifi":      {"lt": "Prisijunk prie privataus Wi-Fi tinklo ir bandyk dar kartą.",
                        "en": "Connect to a private Wi-Fi network and try again."},
    "bridge_stopped": {"lt": "Tiltas sustojo. Jei veikia kita DJ Remote versija, pirmiausia ją uždaryk.",
                        "en": "The bridge stopped. If another DJ Remote version is running, close it first."},
    "bridge_failed":  {"lt": "Nepavyko paleisti tilto. Patikrink privatų Wi‑Fi tinklą.",
                        "en": "Couldn't start the bridge. Check your private Wi‑Fi network."},
    "start":          {"lt": "Paleisti tiltą", "en": "Start Bridge"},
    "copy":           {"lt": "Kopijuoti nuorodą", "en": "Copy Link"},
}

def pairing_url(line, address):
    try:
        p = urlsplit(line.strip())
        if p.scheme == "http" and p.hostname == address and p.port == 8765 and p.path == "/" and p.fragment and not p.username:
            return line.strip()
    except ValueError:
        pass

def trusted_ipv4(address):
    ip = ip_address(address)
    return ip.version == 4 and any(ip in ip_network(n) for n in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16"))

def main():
    import AppKit as A
    import objc
    from Foundation import NSObject, NSData
    from io import BytesIO
    import qrcode

    root = Path(__file__).resolve().parent
    app = A.NSApplication.sharedApplication()
    app.setActivationPolicy_(A.NSApplicationActivationPolicyRegular)
    class Pairing(NSObject):
        task = None
        url = None
        lang = "lt"
        status_key = "hint"
        @objc.python_method
        def t(self, key):
            return TEXTS[key][self.lang]
        @objc.python_method
        def set_status(self, key):
            self.status_key = key
            self.status.setStringValue_(self.t(key))
        def start_(self, _sender):
            self.start.setEnabled_(False)
            self.set_status("connecting")
            Thread(target=self.worker, daemon=True).start()
        @objc.python_method
        def worker(self):
            try:
                addr = next((a for dev in ("en0","en1","en2","en3")
                             if (a := subprocess.run(['/usr/sbin/ipconfig','getifaddr',dev],capture_output=True,text=True,timeout=3).stdout.strip()) and trusted_ipv4(a)), None)
                if not addr:
                    raise RuntimeError("need_wifi")
                profiles = Path.home() / "Library/Application Support/DJ Remote/profiles.json"
                profiles.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
                self.task = subprocess.Popen([sys.executable, "-u", str(root/"server.py"), "--bind",addr,"--observe-flx6","--profiles-file",str(profiles)],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,start_new_session=True)
                for line in self.task.stdout:
                    if url := pairing_url(line,addr):
                        self.performSelectorOnMainThread_withObject_waitUntilDone_("showURL:",url,False)
                self.task.wait()
                self.performSelectorOnMainThread_withObject_waitUntilDone_("failed:","bridge_stopped",False)
            except Exception:
                self.performSelectorOnMainThread_withObject_waitUntilDone_("failed:","bridge_failed",False)
        def showURL_(self,url):
            self.url = url
            b = BytesIO()
            qrcode.make(str(url)).save(b,format="PNG")
            blob = b.getvalue()
            data = NSData.dataWithBytes_length_(blob,len(blob))
            self.qr.setImage_(A.NSImage.alloc().initWithData_(data))
            self.set_status("scan")
            self.copy.setEnabled_(True)
        def failed_(self,message_key):
            self.url=None
            self.qr.setImage_(None)
            self.copy.setEnabled_(False)
            self.start.setEnabled_(True)
            self.set_status(message_key)
        def copyURL_(self,_sender):
            if self.url:
                board=A.NSPasteboard.generalPasteboard()
                board.clearContents()
                board.setString_forType_(self.url,A.NSPasteboardTypeString)
        def toggleLang_(self,_sender):
            self.lang = "en" if self.lang == "lt" else "lt"
            self.title_label.setStringValue_(self.t("title"))
            self.start.setTitle_(self.t("start"))
            self.copy.setTitle_(self.t("copy"))
            self.status.setStringValue_(self.t(self.status_key))
            self.langBtn.setTitle_("EN" if self.lang == "lt" else "LT")
        def applicationShouldTerminateAfterLastWindowClosed_(self,_app):
            return True
        def applicationWillTerminate_(self,_notification):
            p=self.task
            if p and p.poll() is None:
                p.send_signal(signal.SIGINT)
                try: p.wait(timeout=3)
                except subprocess.TimeoutExpired: p.terminate()
    ctl=Pairing.alloc().init()
    app.setDelegate_(ctl)
    wnd=A.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(A.NSMakeRect(0,0,480,455), A.NSWindowStyleMaskTitled|A.NSWindowStyleMaskClosable|A.NSWindowStyleMaskMiniaturizable,A.NSBackingStoreBuffered,False)
    wnd.setTitle_("DJ Remote")
    pane=wnd.contentView()
    def label(value,x,y,w,h,size):
        l=A.NSTextField.labelWithString_(value)
        l.setFrame_(A.NSMakeRect(x,y,w,h))
        l.setAlignment_(A.NSTextAlignmentCenter)
        l.setFont_(A.NSFont.systemFontOfSize_(size))
        pane.addSubview_(l)
        return l
    ctl.title_label=label(ctl.t("title"),20,390,440,40,25)
    ctl.status=label(ctl.t("hint"),20,353,440,34,13)
    ctl.status.setMaximumNumberOfLines_(2)
    ctl.qr=A.NSImageView.alloc().initWithFrame_(A.NSMakeRect(100,65,280,280))
    pane.addSubview_(ctl.qr)
    def button(title,sel,x):
        b=A.NSButton.buttonWithTitle_target_action_(title,ctl,sel)
        b.setFrame_(A.NSMakeRect(x,18,145,30))
        pane.addSubview_(b)
        return b
    ctl.start=button(ctl.t("start"),"start:",84)
    ctl.copy=button(ctl.t("copy"),"copyURL:",250)
    ctl.copy.setEnabled_(False)
    ctl.langBtn=A.NSButton.buttonWithTitle_target_action_("EN",ctl,"toggleLang:")
    ctl.langBtn.setFrame_(A.NSMakeRect(440,420,32,24))
    ctl.langBtn.setFont_(A.NSFont.systemFontOfSize_(11))
    pane.addSubview_(ctl.langBtn)
    wnd.center()
    wnd.makeKeyAndOrderFront_(None)
    app.activateIgnoringOtherApps_(True)
    app.run()

if __name__ == "__main__":
    main()
