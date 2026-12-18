import base64
import hashlib
import json
import os
import threading
import time
import urllib.parse
import uuid
import xml.etree.ElementTree as ET
import requests
import urllib3
import flet as ft

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

MAB_BASE_URL = "https://mab.etisalat.com.eg:11003"
TOKENS_FILE = "sabaa_child_only.json"
PLAN_270 = "Hekaya_XRP_MIX_Parent_7"


class EtisalatChildAPI:
    def __init__(self, log_fn=None):
        self.log = log_fn or print
        self.session = requests.Session()
        self.auth_token = None
        self.current_dial = None
        self.email = None
        self.password = None
        self.device_id = uuid.uuid4().hex[:16]
        self.base_headers = {
            "applicationVersion": "2",
            "applicationName": "MAB",
            "Accept": "text/xml",
            "Language": "ar",
            "APP-BuildNumber": "10752",
            "APP-Version": "37.1.1",
            "OS-Type": "Android",
            "OS-Version": "16",
            "APP-STORE": "GOOGLE",
            "C-Type": "WIFI",
            "Is-Corporate": "false",
            "User-Agent": "okhttp/5.0.0-alpha.11",
            "Content-Type": "text/xml; charset=UTF-8",
        }
        self._cached_mab_url = None
        self._cached_mab_headers = None

    def _sign(self, url_path, body_xml=""):
        h = hashlib.sha256(f"{url_path}{self.device_id}".encode()).hexdigest()
        u = hashlib.sha256(url_path.encode()).hexdigest()
        b = hashlib.sha256(body_xml.encode()).hexdigest() if body_xml else ""
        return h, u, b

    def _prepare_cache(self):
        if not self.current_dial:
            return
        xml_body = (
            "<dialAndLanguageRequest><segmentId>XRP</segmentId>"
            f"<subscriberNumber>{self.current_dial}</subscriberNumber>"
            "<language>1</language><shortCode>ALFTL</shortCode>"
            "</dialAndLanguageRequest>"
        )
        enc = urllib.parse.quote(xml_body)
        mab_path = f"/Saytar/rest/servicemanagement/getGenericConsumptionsV2?requestParam={enc}"
        self._cached_mab_url = MAB_BASE_URL + mab_path
        s_headers = self.base_headers.copy()
        sh, su, _ = self._sign(mab_path, "")
        s_headers.update({"headerSignature": sh, "urlSignature": su})
        self._cached_mab_headers = s_headers

    def login_child(self, email, password, silent=False):
        self.email = (email or "").strip()
        self.password = (password or "").strip()
        if not self.email or not self.password:
            return False

        auth_b64 = base64.b64encode(f"{self.email}:{self.password}".encode("utf-8")).decode("utf-8")
        url_path = "/Saytar/rest/authentication/loginWithPlan"

        for attempt in range(1, 5):
            if not silent:
                self.log(f"[*] جاري تسجيل دخول الفرد ({attempt}/4)...")
            headers = self.base_headers.copy()
            headers.pop("auth", None)
            headers["Authorization"] = f"Basic {auth_b64}"
            login_xml = (
                "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>"
                "<loginRequest>"
                f"<deviceId>{self.device_id}</deviceId>"
                "<firstLoginAttempt>true</firstLoginAttempt>"
                "<modelType>CPH2737</modelType><osVersion>16</osVersion>"
                f"<platform>Android</platform><udid>{self.device_id}</udid>"
                "</loginRequest>"
            )
            h, u, b = self._sign(url_path, login_xml)
            headers.update({"headerSignature": h, "urlSignature": u, "bodySignature": b})
            try:
                r = self.session.post(MAB_BASE_URL + url_path, headers=headers, data=login_xml, timeout=15)
                if r.status_code == 200 and "<status>true</status>" in r.text:
                    self.auth_token = r.headers.get("auth")
                    if self.auth_token:
                        self.base_headers["auth"] = f"Bearer {self.auth_token}"
                        try:
                            root = ET.fromstring(r.text)
                            d = root.find(".//dial")
                            self.current_dial = d.text.strip() if d is not None and d.text else None
                        except Exception:
                            self.current_dial = None
                        if not self.current_dial:
                            try:
                                tp = self.auth_token.split(".")[1]
                                tp += "=" * (-len(tp) % 4)
                                payload = json.loads(base64.b64decode(tp))
                                self.current_dial = payload.get("selectedDial")
                            except Exception:
                                pass
                        self._prepare_cache()
                        if not silent:
                            self.log(f"[✓] تم دخول الفرد بنجاح! الخط: 0{self.current_dial}")
                        return True
            except Exception as e:
                if not silent:
                    self.log(f"[!] خطأ اتصال: {str(e)[:80]}")
            time.sleep(1)
        return False

    def has_extra_line_signal(self):
        if not self._cached_mab_url:
            return False
        try:
            r = self.session.get(self._cached_mab_url, headers=self._cached_mab_headers, timeout=4)
            if r.status_code == 200:
                txt = r.text or ""
                indicators = (
                    "Hekaya_XRP_MIX_Child",
                    "childNumber",
                    "pendingInvitation",
                    "familyMember",
                    "extraUnit",
                )
                return any(k in txt for k in indicators)
        except Exception:
            pass
        return False

    def is_already_on_270(self):
        if not self._cached_mab_url:
            return False
        try:
            r = self.session.get(self._cached_mab_url, headers=self._cached_mab_headers, timeout=4)
            if r.status_code == 200 and PLAN_270 in r.text:
                return True
        except Exception:
            pass
        return False

    def spam_convert_until_270(self, stop_event):
        start_t = time.time()
        url_path = "/Saytar/rest/HekayaPartial/migrate"
        full_url = MAB_BASE_URL + url_path

        if self.email and self.password:
            self.login_child(self.email, self.password, silent=True)

        last_err = ""
        for round_num in range(1, 31):
            if stop_event.is_set():
                return False
            for pid in ["", "950", "952"]:
                if stop_event.is_set():
                    return False
                m_xml = (
                    "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>"
                    "<migrateRequest><addonName></addonName><oMSRatePlan>true</oMSRatePlan>"
                    "<operation>FULL_MIGRATE</operation>"
                    f"<productName>{PLAN_270}</productName>"
                    f"<ratePlanID>{pid}</ratePlanID>"
                    f"<subscriberNumber>{self.current_dial}</subscriberNumber>"
                    "</migrateRequest>"
                )
                headers = self.base_headers.copy()
                h, u, b = self._sign(url_path, m_xml)
                headers.update({"headerSignature": h, "urlSignature": u, "bodySignature": b})
                try:
                    r = self.session.post(full_url, headers=headers, data=m_xml, timeout=6)
                    body = r.text or ""
                    if r.status_code == 200 and (
                        "<status>true</status>" in body.lower()
                        or "success" in body.upper()
                        or ("error" not in body.lower() and "fail" not in body.lower())
                    ):
                        time.sleep(0.4)
                        if self.is_already_on_270():
                            ms = int((time.time() - start_t) * 1000)
                            self.log(f"[✅] تم التحويل إلى حكاية 270 في {ms} مللي ثانية!")
                            return True
                    else:
                        last_err = f"({r.status_code}) {body[:120]}"
                except Exception as e:
                    last_err = str(e)[:100]

            if round_num % 10 == 0:
                self.log(f"[⚡] محاولة ({round_num}/30) — رد السيرفر: {last_err}")
            time.sleep(0.1)

        self.log(f"[!] تعذر التحويل في هذه الدورة. آخر رد: {last_err}")
        return False


def main(page: ft.Page):
    page.title = "السبع — الفرد فقط"
    page.theme_mode = ft.ThemeMode.DARK
    page.bgcolor = "#121212"
    page.padding = 16
    page.rtl = True

    stop_event = threading.Event()
    log_view = ft.ListView(expand=True, spacing=4, auto_scroll=True)

    def add_log(msg: str):
        log_view.controls.append(
            ft.Text(msg, color="#00E676", size=12, selectable=True)
        )
        page.update()

    email_field = ft.TextField(
        label="بريد الفرد (Email)",
        border_color="#D4AF37",
        text_align=ft.TextAlign.LEFT,
    )
    pass_field = ft.TextField(
        label="كلمة سر الفرد (Password)",
        password=True,
        can_reveal_password=True,
        border_color="#D4AF37",
        text_align=ft.TextAlign.LEFT,
    )

    if os.path.exists(TOKENS_FILE):
        try:
            with open(TOKENS_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
            email_field.value = saved.get("email", "")
            pass_field.value = saved.get("password", "")
        except Exception:
            pass

    start_btn = ft.ElevatedButton(
        "تشغيل",
        bgcolor="#1B6B3A",
        color="white",
        expand=True,
    )
    stop_btn = ft.ElevatedButton(
        "إيقاف",
        bgcolor="#8B1E1E",
        color="white",
        expand=True,
        disabled=True,
    )

    def run_worker(email, password):
        api = EtisalatChildAPI(log_fn=add_log)
        if not api.login_child(email, password):
            add_log("[!] فشل دخول الفرد، تأكد من البيانات.")
            start_btn.disabled = False
            stop_btn.disabled = True
            page.update()
            return

        try:
            with open(TOKENS_FILE, "w", encoding="utf-8") as f:
                json.dump({"dial": api.current_dial, "email": email, "password": password}, f, indent=2)
            add_log(f"[💾] تم حفظ بيانات الفرد في {TOKENS_FILE}")
        except Exception:
            pass

        cycle = 1
        while not stop_event.is_set():
            add_log(f"[*] مراقبة ({cycle}) — بانتظار إشارة خط إضافي...")
            while not stop_event.is_set() and not api.has_extra_line_signal():
                time.sleep(0.25)

            if stop_event.is_set():
                break

            add_log("[⚡] تم رصد خط إضافي! جاري ضخ طلبات التحويل لـ 270...")
            api.spam_convert_until_270(stop_event)

            add_log("[*] بانتظار زوال إشارة الخط الإضافي للدورة التالية...")
            while not stop_event.is_set() and api.has_extra_line_signal():
                time.sleep(0.25)
            cycle += 1

        add_log("[■] تم الإيقاف.")
        start_btn.disabled = False
        stop_btn.disabled = True
        page.update()

    def on_start(e):
        email = (email_field.value or "").strip()
        password = (pass_field.value or "").strip()
        if not email or not password:
            add_log("[!] اكتب بريد الفرد وكلمة السر أولًا.")
            return
        stop_event.clear()
        start_btn.disabled = True
        stop_btn.disabled = False
        page.update()
        threading.Thread(target=run_worker, args=(email, password), daemon=True).start()

    def on_stop(e):
        stop_event.set()
        add_log("[*] جاري الإيقاف...")

    start_btn.on_click = on_start
    stop_btn.on_click = on_stop

    page.add(
        ft.Text("🦁 السبع — مراقبة الفرد وتحويل 270 🦁", size=18, weight=ft.FontWeight.BOLD, color="#D4AF37"),
        email_field,
        pass_field,
        ft.Row([start_btn, stop_btn], spacing=10),
        ft.Container(
            content=log_view,
            bgcolor="#0B0B0B",
            border_radius=8,
            padding=10,
            expand=True,
        ),
    )


if __name__ == "__main__":
    ft.app(target=main)
