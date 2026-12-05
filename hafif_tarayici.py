import os
import sys
import gc
import time
import sqlite3
from datetime import datetime
from urllib.parse import quote_plus

# ==============================================================================
# CHROMIUM BELLEK OPTİMİZASYON BAYRAKLARI (QApplication'dan ÖNCE ayarlanmalı)
# ==============================================================================
os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (
    "--renderer-process-limit=1 "         # Tüm sekmeleri tek renderer işleminde tutar (Dev RAM tasarrufu)
    "--js-flags=--optimize-for-size "     # V8 JavaScript motorunu hız yerine minimum RAM için optimize eder
    "--disable-background-networking "    # Arka plan ağ isteklerini kapatır
    "--disable-sync "                     # Senkronizasyon servislerini kapatır
    "--disable-translate "                # Çeviri modülünü kapatır
    "--disable-extensions "               # Eklenti alt yapısını yüklemez
    "--disable-logging"                   # Gereksiz loglamayı kapatır
)

from PyQt5.QtCore import Qt, QUrl, QTimer
from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QToolBar, QAction, QLineEdit, QTabWidget, QPushButton,
    QLabel, QDialog, QTableWidget, QTableWidgetItem, QHeaderView,
    QMessageBox, QStatusBar, QShortcut
)
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWebEngineWidgets import (
    QWebEngineView, QWebEnginePage, QWebEngineProfile, QWebEngineSettings
)

# Yeni sekme açıldığında 100 MB RAM yemeyen ultra hafif yerel başlangıç sayfası
YENI_SEKME_HTML = """
<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8">
<style>
  body {
    margin: 0; height: 100vh; display: flex; flex-direction: column;
    align-items: center; justify-content: center;
    background: #181a1f; color: #e4e6eb; font-family: system-ui, sans-serif;
  }
  h1 { font-weight: 500; margin-bottom: 8px; letter-spacing: 1px; }
  p { color: #9aa0a6; font-size: 13px; margin-bottom: 24px; }
  form { display: flex; width: 90%; max-width: 520px; }
  input {
    flex: 1; padding: 12px 16px; border: 1px solid #353842;
    border-radius: 24px 0 0 24px; background: #22252c; color: #fff;
    font-size: 15px; outline: none;
  }
  input:focus { border-color: #4c8bf5; }
  button {
    padding: 12px 22px; border: none; border-radius: 0 24px 24px 0;
    background: #4c8bf5; color: #fff; font-size: 15px; cursor: pointer;
  }
  button:hover { background: #3b78e7; }
</style>
</head>
<body>
  <h1>Hafif Tarayıcı</h1>
  <p>Düşük RAM Modu Aktif • Geçmiş Otomatik Kaydediliyor</p>
  <form action="https://www.google.com/search" method="GET">
    <input type="text" name="q" placeholder="Google'da ara..." autofocus required>
    <button type="submit">Ara</button>
  </form>
</body>
</html>
"""


def url_hazirla(metin: str) -> str:
    """Girilen metni URL'ye veya Google aramasına dönüştürür."""
    metin = metin.strip()
    if not metin:
        return "about:blank"
    if metin.startswith(("http://", "https://", "about:", "file://")):
        return metin
    if " " not in metin and ("." in metin or metin.startswith(("localhost", "127.0.0.1"))):
        on_ek = "http://" if metin.startswith(("localhost", "127.0.0.1")) else "https://"
        return on_ek + metin
    return f"https://www.google.com/search?q={quote_plus(metin)}"


# ==============================================================================
# SQLITE GEÇMİŞ YÖNETİCİSİ (RAM tüketmeden doğrudan diskte saklar)
# ==============================================================================
class GecmisYoneticisi:
    def __init__(self):
        klasor = os.path.dirname(os.path.abspath(__file__))
        self.db_yolu = os.path.join(klasor, "tarayici_gecmis.db")
        self.conn = sqlite3.connect(self.db_yolu)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS gecmis (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                baslik TEXT,
                url TEXT,
                tarih TEXT
            )
        """)
        self.conn.commit()

    def ekle(self, baslik: str, url: str) -> int:
        tarih = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cur = self.conn.execute(
            "INSERT INTO gecmis (baslik, url, tarih) VALUES (?, ?, ?)",
            (baslik, url, tarih)
        )
        self.conn.commit()
        return cur.lastrowid

    def baslik_guncelle(self, kayit_id: int, baslik: str):
        self.conn.execute(
            "UPDATE gecmis SET baslik = ? WHERE id = ?",
            (baslik, kayit_id)
        )
        self.conn.commit()

    def listele(self, arama: str = "", limit: int = 300):
        if arama.strip():
            like = f"%{arama.strip()}%"
            cur = self.conn.execute(
                "SELECT id, tarih, baslik, url FROM gecmis "
                "WHERE baslik LIKE ? OR url LIKE ? ORDER BY id DESC LIMIT ?",
                (like, like, limit)
            )
        else:
            cur = self.conn.execute(
                "SELECT id, tarih, baslik, url FROM gecmis ORDER BY id DESC LIMIT ?",
                (limit,)
            )
        return cur.fetchall()

    def temizle(self):
        self.conn.execute("DELETE FROM gecmis")
        self.conn.commit()
        self.conn.execute("VACUUM")

    def kapat(self):
        self.conn.close()


# ==============================================================================
# GEÇMİŞ PENCERESİ (Ctrl + H)
# ==============================================================================
class GecmisPenceresi(QDialog):
    def __init__(self, gecmis_yoneticisi: GecmisYoneticisi, url_ac_cb, parent=None):
        super().__init__(parent)
        self.gecmis = gecmis_yoneticisi
        self.url_ac_cb = url_ac_cb
        self.setWindowTitle("Tarayıcı Geçmişi")
        self.resize(780, 480)

        layout = QVBoxLayout(self)

        # Üst arama ve temizleme çubuğu
        ust = QHBoxLayout()
        self.arama_kutusu = QLineEdit()
        self.arama_kutusu.setPlaceholderText("Geçmişte ara (başlık veya adres)...")
        self.arama_kutusu.textChanged.connect(self.verileri_yukle)
        ust.addWidget(self.arama_kutusu)

        temizle_btn = QPushButton("Tüm Geçmişi Sil")
        temizle_btn.clicked.connect(self.tumunu_sil)
        ust.addWidget(temizle_btn)
        layout.addLayout(ust)

        # Tablo
        self.tablo = QTableWidget(0, 3)
        self.tablo.setHorizontalHeaderLabels(["Tarih", "Başlık", "Adres (Açmak için çift tıklayın)"])
        self.tablo.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.tablo.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.tablo.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.tablo.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tablo.setSelectionBehavior(QTableWidget.SelectRows)
        self.tablo.cellDoubleClicked.connect(self.satira_cift_tiklandi)
        layout.addWidget(self.tablo)

        self.verileri_yukle()

    def verileri_yukle(self):
        kayitlar = self.gecmis.listele(self.arama_kutusu.text())
        self.tablo.setRowCount(len(kayitlar))
        for satir, (_, tarih, baslik, url) in enumerate(kayitlar):
            self.tablo.setItem(satir, 0, QTableWidgetItem(tarih))
            self.tablo.setItem(satir, 1, QTableWidgetItem(baslik or url))
            url_item = QTableWidgetItem(url)
            url_item.setData(Qt.UserRole, url)
            self.tablo.setItem(satir, 2, url_item)

    def satira_cift_tiklandi(self, satir, _sutun):
        url = self.tablo.item(satir, 2).data(Qt.UserRole)
        if url:
            self.url_ac_cb(url)
            self.close()

    def tumunu_sil(self):
        cevap = QMessageBox.question(
            self, "Onay", "Tüm tarayıcı geçmişi kalıcı olarak silinsin mi?",
            QMessageBox.Yes | QMessageBox.No
        )
        if cevap == QMessageBox.Yes:
            self.gecmis.temizle()
            self.verileri_yukle()


# ==============================================================================
# ÖZEL WEB SAYFASI (Yeni Sekmede Açılan Linkleri Yakalar)
# ==============================================================================
class OzelSayfa(QWebEnginePage):
    def __init__(self, profile, yeni_sekme_cb, parent=None):
        super().__init__(profile, parent)
        self.yeni_sekme_cb = yeni_sekme_cb

    def createWindow(self, _type):
        arka_plan = (_type == QWebEnginePage.WebBrowserBackgroundTab)
        yeni_sekme = self.yeni_sekme_cb(url=None, arka_plan=arka_plan)
        if yeni_sekme and yeni_sekme.webview:
            return yeni_sekme.webview.page()
        return None


# ==============================================================================
# SEKME BİLEŞENİ (Uyuma / Uyanma Özelliğiyle RAM Yönetimi)
# ==============================================================================
class TarayiciSekmesi(QWidget):
    def __init__(self, ana_pencere, url="about:blank", otomatik_yukle=True):
        super().__init__()
        self.ana_pencere = ana_pencere
        self.url_str = url if url else "about:blank"
        self.baslik = "Yeni Sekme"
        self.uyuyor = False
        self.son_aktif_zaman = time.time()
        self.son_kaydedilen_url = ""
        self.son_kayit_id = None
        self.webview = None

        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(0, 0, 0, 0)

        # Uyutulmuş sekme yer tutucusu (neredeyse 0 byte RAM)
        self.uyku_widget = QWidget()
        uyku_layout = QVBoxLayout(self.uyku_widget)
        uyku_layout.setAlignment(Qt.AlignCenter)
        bilgi = QLabel("💤 Bu sekme RAM tasarrufu için uyutuldu.\nSekmeye tıkladığınızda otomatik olarak uyanacaktır.")
        bilgi.setAlignment(Qt.AlignCenter)
        bilgi.setStyleSheet("color: #666; font-size: 14px; margin-bottom: 10px;")
        uyandir_btn = QPushButton("Şimdi Uyandır")
        uyandir_btn.clicked.connect(self.uyandir)
        uyku_layout.addWidget(bilgi)
        uyku_layout.addWidget(uyandir_btn, alignment=Qt.AlignCenter)
        self.uyku_widget.hide()
        self.layout.addWidget(self.uyku_widget)

        self._webview_olustur(otomatik_yukle=otomatik_yukle)

    def _webview_olustur(self, otomatik_yukle=True):
        self.webview = QWebEngineView(self)
        sayfa = OzelSayfa(
            QWebEngineProfile.defaultProfile(),
            self.ana_pencere.yeni_sekme_ekle,
            self.webview
        )
        self.webview.setPage(sayfa)

        # Sinyaller
        self.webview.urlChanged.connect(self._url_degisti)
        self.webview.titleChanged.connect(self._baslik_degisti)
        self.webview.loadProgress.connect(self._yukleme_ilerledi)
        self.webview.loadFinished.connect(self._yukleme_bitti)

        self.layout.addWidget(self.webview)

        if otomatik_yukle:
            self.git(self.url_str)

    def git(self, url: str):
        if self.uyuyor:
            self.url_str = url
            self.uyandir()
            return
        self.url_str = url
        if url == "about:blank":
            self.webview.setHtml(YENI_SEKME_HTML, QUrl("about:blank"))
        else:
            self.webview.setUrl(QUrl(url))

    def uyut(self):
        """Sekmeyi RAM'den tamamen boşaltır, yalnızca URL ve başlığı saklar."""
        if self.uyuyor or not self.webview:
            return
        mevcut_url = self.webview.url().toString()
        if mevcut_url:
            self.url_str = mevcut_url
        mevcut_baslik = self.webview.title()
        if mevcut_baslik:
            self.baslik = mevcut_baslik

        self.webview.stop()
        self.layout.removeWidget(self.webview)
        self.webview.setParent(None)
        self.webview.deleteLater()
        self.webview = None
        self.uyuyor = True

        self.uyku_widget.show()
        self.ana_pencere.sekme_basligini_guncelle(self, f"💤 {self.baslik}")
        gc.collect()

    def uyandir(self):
        """Uyuyan sekmeyi yeniden oluşturur ve kaldığı adresi yükler."""
        if not self.uyuyor and self.webview is not None:
            return
        self.uyku_widget.hide()
        self.uyuyor = False
        self.son_aktif_zaman = time.time()
        self._webview_olustur(otomatik_yukle=True)
        self.ana_pencere.sekme_basligini_guncelle(self, self.baslik)

    def dondur(self, durum: bool):
        """Arka plan sekmesinin CPU/JS kullanımını dondurur veya çözer."""
        if self.webview and not self.uyuyor:
            try:
                hedef = QWebEnginePage.Frozen if durum else QWebEnginePage.Active
                self.webview.page().setLifecycleState(hedef)
            except AttributeError:
                pass

    def _url_degisti(self, qurl: QUrl):
        u = qurl.toString()
        self.url_str = u
        if self.ana_pencere.aktif_sekme() == self:
            self.ana_pencere.url_bar_guncelle(u)

        # Geçmişe kaydet (about:blank ve boş adresler hariç)
        if u and not u.startswith(("about:", "data:", "javascript:")) and u != self.son_kaydedilen_url:
            self.son_kaydedilen_url = u
            self.son_kayit_id = self.ana_pencere.gecmis.ekle(self.baslik or u, u)

    def _baslik_degisti(self, yeni_baslik: str):
        if yeni_baslik:
            self.baslik = yeni_baslik
            self.ana_pencere.sekme_basligini_guncelle(self, yeni_baslik)
            if self.son_kayit_id is not None:
                self.ana_pencere.gecmis.baslik_guncelle(self.son_kayit_id, yeni_baslik)

    def _yukleme_ilerledi(self, yuzde: int):
        if self.ana_pencere.aktif_sekme() == self:
            self.ana_pencere.durum_mesaji(f"Yükleniyor... %{yuzde}")

    def _yukleme_bitti(self, _ok: bool):
        if self.ana_pencere.aktif_sekme() == self:
            self.ana_pencere.durum_mesaji_guncelle()

    def temizle(self):
        if self.webview:
            self.webview.stop()
            self.layout.removeWidget(self.webview)
            self.webview.setParent(None)
            self.webview.deleteLater()
            self.webview = None


# ==============================================================================
# ANA TARAYICI PENCERESİ
# ==============================================================================
class HafifTarayici(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Hafif Web Tarayıcı (Düşük RAM)")
        self.setGeometry(100, 100, 1200, 780)

        self.gecmis = GecmisYoneticisi()
        self.oto_uyku_aktif = True
        self.gorseller_kapali = False
        self.son_sekme = None

        self._motor_ayarlarini_yap()
        self._arayuzu_kur()
        self._kisayollari_kur()

        # Arka plan sekmelerini 60 saniye sonra uyutan zamanlayıcı
        self.uyku_timer = QTimer(self)
        self.uyku_timer.timeout.connect(self.otomatik_uyut_kontrol)
        self.uyku_timer.start(10000)  # Her 10 saniyede bir kontrol

        # İlk sekmeyi aç
        self.yeni_sekme_ekle("about:blank")

    def _motor_ayarlarini_yap(self):
        # Disk önbelleğini 15 MB ile sınırla (RAM şişmesini önler)
        profil = QWebEngineProfile.defaultProfile()
        profil.setHttpCacheType(QWebEngineProfile.DiskHttpCache)
        profil.setHttpCacheMaximumSize(15 * 1024 * 1024)
        profil.setSpellCheckEnabled(False)

        # Ağır tarayıcı özelliklerini kapat
        ayar = QWebEngineSettings.globalSettings()
        ayar.setAttribute(QWebEngineSettings.PluginsEnabled, False)
        ayar.setAttribute(QWebEngineSettings.DnsPrefetchEnabled, False)
        ayar.setAttribute(QWebEngineSettings.ScrollAnimatorEnabled, False)
        ayar.setAttribute(QWebEngineSettings.PlaybackRequiresUserGesture, True)
        ayar.setAttribute(QWebEngineSettings.WebGLEnabled, False)

    def _arayuzu_kur(self):
        # Üst araç çubuğu
        navbar = QToolBar("Navigasyon")
        navbar.setMovable(False)
        self.addToolBar(navbar)

        geri_btn = QAction("◀", self)
        geri_btn.setToolTip("Geri")
        geri_btn.triggered.connect(lambda: self._aktif_webview_islem("back"))
        navbar.addAction(geri_btn)

        ileri_btn = QAction("▶", self)
        ileri_btn.setToolTip("İleri")
        ileri_btn.triggered.connect(lambda: self._aktif_webview_islem("forward"))
        navbar.addAction(ileri_btn)

        yenile_btn = QAction("↻", self)
        yenile_btn.setToolTip("Yenile (F5)")
        yenile_btn.triggered.connect(lambda: self._aktif_webview_islem("reload"))
        navbar.addAction(yenile_btn)

        anasayfa_btn = QAction("🏠", self)
        anasayfa_btn.setToolTip("Ana Sayfa")
        anasayfa_btn.triggered.connect(lambda: self.aktif_sekme().git("about:blank"))
        navbar.addAction(anasayfa_btn)

        # Adres çubuğu
        self.url_bar = QLineEdit()
        self.url_bar.setPlaceholderText("Web adresi girin veya Google'da arayın...")
        self.url_bar.returnPressed.connect(self.url_git)
        navbar.addWidget(self.url_bar)

        # Geçmiş butonu
        gecmis_btn = QAction("🕒 Geçmiş", self)
        gecmis_btn.setToolTip("Geçmişi Görüntüle (Ctrl+H)")
        gecmis_btn.triggered.connect(self.gecmis_penceresi_ac)
        navbar.addAction(gecmis_btn)

        # Görsel engelleme (Ultra Hafif Mod)
        self.gorsel_btn = QAction("🖼️ Görsel: Açık", self)
        self.gorsel_btn.setCheckable(True)
        self.gorsel_btn.setToolTip("Görselleri kapatarak RAM ve internet tasarrufu yapın")
        self.gorsel_btn.triggered.connect(self.gorsel_modu_degistir)
        navbar.addAction(self.gorsel_btn)

        # Manuel RAM temizleme butonu
        ram_btn = QAction("⚡ RAM Temizle", self)
        ram_btn.setToolTip("Tüm arka plan sekmelerini uyut ve önbelleği temizle")
        ram_btn.triggered.connect(self.ram_temizle)
        navbar.addAction(ram_btn)

        # Sekme alanı
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.tabCloseRequested.connect(self.sekme_kapat)
        self.tabs.currentChanged.connect(self.sekme_degisti)

        # Sağ üst "+" Yeni Sekme butonu
        yeni_btn = QPushButton("+")
        yeni_btn.setFixedSize(28, 24)
        yeni_btn.setToolTip("Yeni Sekme (Ctrl+T)")
        yeni_btn.clicked.connect(lambda: self.yeni_sekme_ekle("about:blank"))
        self.tabs.setCornerWidget(yeni_btn, Qt.TopRightCorner)

        self.setCentralWidget(self.tabs)

        # Alt durum çubuğu
        self.status = QStatusBar()
        self.setStatusBar(self.status)
        self.durum_mesaji_guncelle()

    def _kisayollari_kur(self):
        QShortcut(QKeySequence("Ctrl+T"), self, lambda: self.yeni_sekme_ekle("about:blank"))
        QShortcut(QKeySequence("Ctrl+W"), self, lambda: self.sekme_kapat(self.tabs.currentIndex()))
        QShortcut(QKeySequence("Ctrl+H"), self, self.gecmis_penceresi_ac)
        QShortcut(QKeySequence("Ctrl+L"), self, lambda: (self.url_bar.setFocus(), self.url_bar.selectAll()))
        QShortcut(QKeySequence("F5"), self, lambda: self._aktif_webview_islem("reload"))

    def aktif_sekme(self) -> TarayiciSekmesi:
        return self.tabs.currentWidget()

    def _aktif_webview_islem(self, islem: str):
        sekme = self.aktif_sekme()
        if sekme and sekme.webview and not sekme.uyuyor:
            getattr(sekme.webview, islem)()

    def yeni_sekme_ekle(self, url="about:blank", arka_plan=False):
        if isinstance(url, bool):
            url = "about:blank"
        otomatik = url is not None
        sekme = TarayiciSekmesi(self, url=url or "about:blank", otomatik_yukle=otomatik)
        idx = self.tabs.addTab(sekme, "Yeni Sekme")
        if not arka_plan:
            self.tabs.setCurrentIndex(idx)
            self.url_bar.setFocus()
        self.durum_mesaji_guncelle()
        return sekme

    def sekme_kapat(self, index: int):
        if index < 0:
            return
        if self.tabs.count() == 1:
            # Son sekme kapatılırsa sıfırla
            sekme = self.tabs.widget(0)
            sekme.git("about:blank")
            self.sekme_basligini_guncelle(sekme, "Yeni Sekme")
            return

        sekme = self.tabs.widget(index)
        if self.son_sekme == sekme:
            self.son_sekme = None
        self.tabs.removeTab(index)
        sekme.temizle()
        sekme.deleteLater()
        gc.collect()
        self.durum_mesaji_guncelle()

    def sekme_degisti(self, index: int):
        # Önceki sekmeyi dondur ve zaman damgası koy
        if self.son_sekme is not None and self.tabs.indexOf(self.son_sekme) != -1:
            self.son_sekme.son_aktif_zaman = time.time()
            self.son_sekme.dondur(True)

        yeni_sekme = self.tabs.widget(index)
        self.son_sekme = yeni_sekme
        if not yeni_sekme:
            return

        if yeni_sekme.uyuyor:
            yeni_sekme.uyandir()
        else:
            yeni_sekme.dondur(False)

        self.url_bar_guncelle(yeni_sekme.url_str)
        self.durum_mesaji_guncelle()

    def sekme_basligini_guncelle(self, sekme: TarayiciSekmesi, baslik: str):
        idx = self.tabs.indexOf(sekme)
        if idx != -1:
            kisa = (baslik[:22] + "...") if len(baslik) > 25 else baslik
            self.tabs.setTabText(idx, kisa)
            self.tabs.setTabToolTip(idx, baslik)

    def url_git(self):
        sekme = self.aktif_sekme()
        if sekme:
            hedef = url_hazirla(self.url_bar.text())
            sekme.git(hedef)

    def url_bar_guncelle(self, url: str):
        if not url or url == "about:blank":
            self.url_bar.clear()
        else:
            self.url_bar.setText(url)
            self.url_bar.setCursorPosition(0)

    def gorsel_modu_degistir(self):
        self.gorseller_kapali = not self.gorseller_kapali
        QWebEngineSettings.globalSettings().setAttribute(
            QWebEngineSettings.AutoLoadImages, not self.gorseller_kapali
        )
        self.gorsel_btn.setText("🚫 Görsel: Kapalı" if self.gorseller_kapali else "🖼️ Görsel: Açık")
        self._aktif_webview_islem("reload")

    def otomatik_uyut_kontrol(self):
        if not self.oto_uyku_aktif:
            return
        su_an = time.time()
        aktif = self.aktif_sekme()
        degisti = False

        for i in range(self.tabs.count()):
            sekme = self.tabs.widget(i)
            if sekme is aktif or sekme.uyuyor:
                continue
            # Ses çalan (ör. YouTube müzik) sekmeleri uyutma
            try:
                if sekme.webview and sekme.webview.page().recentlyAudible():
                    continue
            except AttributeError:
                pass
            # 60 saniyedir arka plandaysa uyut
            if su_an - sekme.son_aktif_zaman >= 60:
                sekme.uyut()
                degisti = True

        if degisti:
            self.durum_mesaji_guncelle()

    def ram_temizle(self):
        aktif = self.aktif_sekme()
        uyutulan_sayisi = 0
        for i in range(self.tabs.count()):
            sekme = self.tabs.widget(i)
            if sekme is not aktif and not sekme.uyuyor:
                sekme.uyut()
                uyutulan_sayisi += 1

        QWebEngineProfile.defaultProfile().clearHttpCache()
        gc.collect()
        self.durum_mesaji(f"RAM temizlendi! {uyutulan_sayisi} arka plan sekmesi uyutuldu.")

    def gecmis_penceresi_ac(self):
        pencere = GecmisPenceresi(
            self.gecmis,
            url_ac_cb=lambda u: self.yeni_sekme_ekle(u),
            parent=self
        )
        pencere.exec_()

    def durum_mesaji(self, mesaj: str):
        self.status.showMessage(mesaj)

    def durum_mesaji_guncelle(self):
        toplam = self.tabs.count()
        uyuyan = sum(1 for i in range(toplam) if self.tabs.widget(i).uyuyor)
        aktif = toplam - uyuyan
        self.status.showMessage(f"Aktif Sekme: {aktif}  |  Uyuyan Sekme (0 MB RAM): {uyuyan}  |  Düşük RAM Modu")

    def closeEvent(self, event):
        self.uyku_timer.stop()
        for i in range(self.tabs.count()):
            self.tabs.widget(i).temizle()
        self.gecmis.kapat()
        event.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setApplicationName("Hafif Web Tarayıcı")
    pencere = HafifTarayici()
    pencere.show()
    sys.exit(app.exec_())
