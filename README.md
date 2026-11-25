# ایستگاه زمینی کوادکوپتر XeroxUAV (`real-time-cam`)

سامانه‌ی تحت‌وبِ کم‌تأخیر برای **پخش زنده‌ی تصویر دوربین** (`WebRTC / WHEP`) در کنار **تله‌متری زنده‌ی کنترلر پرواز** (`MAVLink 2` روی `FastAPI` + `WebSocket`) برای تیم کوادکوپتر **XeroxUAV**.

> **قانون طلایی ایمنی (حتماً پیش از شروع بخوانید):**
> ۱. در تمام تست‌های آزمایشگاهی، دیباگ نرم‌افزار و تنظیمات روی میز، **ملخ‌ها باید فیزیکی از روی موتورها باز شده باشند.**
> ۲. پایه‌های GPIO روی Raspberry Pi **فقط منطق `3.3V`** دارند؛ هرگز پین `5V` یا `4V5` را به پایه‌های سیگنال GPIO وصل نکنید.
> ۳. بک‌اند فعلی در حالت **فقط‌خواندنی (Read-Only)** کار می‌کند و هیچ پارامتری را در حافظه‌ی فلش کنترلر پرواز تغییر نمی‌دهد.

---

## معماری کلی سیستم

```text
                       [ Raspberry Pi 4 (روی پرنده) ]                          [ لپ‌تاپ ایستگاه زمینی ]

  Arducam B0495 ──USB3──► GStreamer (x264enc) ──RTSP :8554──► MediaMTX ──WebRTC/WHEP :8889──┐
                                                                                            ├──► مرورگر وب
  SpeedyBee F405 ◄─UART4─► mavlink-routerd   ──UDP :14550──► xerox-gcs ──WS :8080──────────┘    (ویدیو + تله‌متری)
   (ArduPilot)   GPIO 8/9                                    (FastAPI)
```

---

## ۱. اجرای سریع بدون سخت‌افزار (حالت آزمایشی `--demo`)

اگر فقط می‌خواهید رابط وب و پنل تله‌متری را روی لپ‌تاپ خودتان ببینید و کدنویسی کنید (بدون نیاز به Pi، دوربین یا کنترلر پرواز):

```powershell
git clone https://github.com/parsaahady/configurator.git
cd configurator
uv sync --locked --dev
uv run xerox-gcs --demo
```

سپس در مرورگر آدرس `http://127.0.0.1:8080` را باز کنید. تله‌متری شبیه‌سازی‌شده با نرخ `10 Hz` نمایش داده می‌شود.

---

## ۲. پیش‌نیازها و آماده‌سازی شبکه (قبل از اجرای واقعی)

1. **الزام وای‌فای `5 GHz`:** دوربین `Arducam B0495` روی درگاه آبی **USB 3.0** کار می‌کند. سیگنال USB 3.0 روی باند `2.4 GHz` نویز رادیویی می‌اندازد و باعث قطع شدن SSH و وای‌فای Pi می‌شود. هات‌اسپات لپ‌تاپ یا مودم آزمایشگاه را **حتماً روی باند `5 GHz`** تنظیم کنید.
2. **پیدا کردن IP لپ‌تاپ (`<LAPTOP_IP>`):** هر دو دستگاه (لپ‌تاپ و Raspberry Pi) باید به یک شبکه وصل باشند. در PowerShell لپ‌تاپ بزنید:
   ```powershell
   ipconfig | Select-String "IPv4"
   ```
   آدرس نمایش‌داده‌شده در شبکه‌ی بی‌سیم را در تمام دستورات بعدی به جای `<LAPTOP_IP>` قرار دهید *(هرگز IP واقعی را داخل فایل‌های Git کامیت نکنید)*.
3. **باز کردن پورت‌ها در فایروال ویندوز (فقط بار اول — در PowerShell با Run as Administrator):**
   ```powershell
   New-NetFirewallRule -DisplayName "XeroxUAV MAVLink UDP 14550" -Direction Inbound -Protocol UDP -LocalPort 14550 -Action Allow
   New-NetFirewallRule -DisplayName "XeroxUAV MediaMTX RTSP 8554" -Direction Inbound -Protocol TCP -LocalPort 8554 -Action Allow
   New-NetFirewallRule -DisplayName "XeroxUAV MediaMTX WHEP 8889" -Direction Inbound -Protocol TCP -LocalPort 8889 -Action Allow
   New-NetFirewallRule -DisplayName "XeroxUAV MediaMTX ICE 8189"  -Direction Inbound -Protocol UDP -LocalPort 8189  -Action Allow
   ```

### جدول پورت‌های سامانه

| سرویس | پروتکل و پورت | محل اجرا | کاربرد |
|---|---|---|---|
| `MediaMTX RTSP` | `TCP 8554` | لپ‌تاپ | دریافت استریم H.264 از Raspberry Pi (`rtsp://<LAPTOP_IP>:8554/cam`) |
| `MediaMTX WHEP` | `TCP 8889` | لپ‌تاپ | تحویل WebRTC به مرورگر (`http://127.0.0.1:8889/cam/whep`) |
| `MediaMTX ICE` | `UDP 8189` | لپ‌تاپ | کانال رسانه WebRTC بدون نیاز به اینترنت و سرور STUN |
| `MediaMTX HLS` | `TCP 8888` | لپ‌تاپ | پخش جایگزین HLS در صورت نیاز |
| `xerox-gcs` | `TCP 8080` | لپ‌تاپ | سرو صفحه‌ی وب و وب‌سوکت تله‌متری (`/ws/telemetry`) |
| `MAVLink In` | `UDP 14550` | لپ‌تاپ | دریافت بسته‌های MAVLink از `mavlink-routerd` |

---

## ۳. سیم‌کشی و آماده‌سازی یک‌بارمصرف روی Raspberry Pi

### الف) سیم‌کشی UART بین `SpeedyBee F405 V5` و `Raspberry Pi 4` (`UART4`)

از واحد سخت‌افزاری `PL011` روی **`UART4`** استفاده می‌کنیم (پایدار و مستقل از فرکانس پردازنده). به تفاوت **شماره GPIO** و **شماره پین فیزیکی روی برد** دقت کنید:

| نقش روی Raspberry Pi | شماره BCM | شماره پین فیزیکی هدر ۴۰ پین | اتصال به پَدِ روی FC |
|---|---|---|---|
| فرستنده Pi (`TXD4`) | **`GPIO 8`** | **پین فیزیکی `24`** (ردیف بیرون، پین ۱۲ از بالا) | پَدِ **`RX`** (ضربدری) |
| گیرنده Pi (`RXD4`) | **`GPIO 9`** | **پین فیزیکی `21`** (ردیف داخل، پین ۱۱ از بالا) | پَدِ **`TX`** (ضربدری) |
| زمین مشترک (`GND`) | — | پین فیزیکی **`6`**، **`20`** یا **`25`** | پَدِ **`G`** |

برای فعال‌سازی `UART4` روی Raspberry Pi (فقط بار اول؛ رابط `SPI0` نباید هم‌زمان روشن باشد):

```bash
sudo sed -i 's/^dtparam=spi=on/#dtparam=spi=on/' /boot/firmware/config.txt
grep -qxF 'dtoverlay=uart4' /boot/firmware/config.txt || echo 'dtoverlay=uart4' | sudo tee -a /boot/firmware/config.txt
sudo usermod -aG dialout,video $USER
sudo reboot
```

پس از بالا آمدن Pi، با دستور زیر مطمئن شوید `/dev/ttyAMA4` ساخته شده و پایه‌های ۸ و ۹ در حالت `TXD4 / RXD4` هستند:

```bash
ls -l /dev/ttyAMA4 && pinctrl get 8,9
```

### ب) نصب پیش‌نیازهای دوربین و ساخت `mavlink-routerd` روی Pi (فقط بار اول)

```bash
# ۱. ابزارهای V4L2 و GStreamer
sudo apt update
sudo apt install -y v4l-utils gstreamer1.0-tools \
  gstreamer1.0-plugins-base gstreamer1.0-plugins-good \
  gstreamer1.0-plugins-bad gstreamer1.0-plugins-ugly gstreamer1.0-rtsp

# ۲. کامپایل و نصب mavlink-routerd (روی Debian 13 بسته‌ی systemd-dev الزامی است)
sudo apt install -y git meson ninja-build pkg-config gcc g++ systemd systemd-dev
git clone https://github.com/mavlink-router/mavlink-router.git ~/mavlink-router
cd ~/mavlink-router
git submodule update --init --recursive
meson setup build .
ninja -C build
sudo ninja -C build install
```

---

## ۴. راه‌اندازی کامل سامانه (گام‌به‌گام هنگام تست تیمی)

برای اجرای هم‌زمان تصویر و تله‌متری، **۲ ترمینال روی لپ‌تاپ** و **۲ ترمینال SSH روی Raspberry Pi** باز کنید:

### گام ۱ — روی لپ‌تاپ (ترمینال ۱): اجرای سرور رسانه `MediaMTX`

از پوشه‌ی مخزن، فایل تنظیمات آماده‌ی پروژه (`configs/mediamtx.yml`) را به `mediamtx` بدهید:

```powershell
cd C:\Users\<username>\Documents\configurator
.\bin\mediamtx.exe .\configs\mediamtx.yml
```

### گام ۲ — روی لپ‌تاپ (ترمینال ۲): اجرای بک‌اند ایستگاه زمینی (`xerox-gcs`)

```powershell
cd C:\path\to\configurator
uv run xerox-gcs --mavlink udpin:0.0.0.0:14550
```

### گام ۳ — روی Raspberry Pi (ترمینال SSH ۱): ارسال زنده‌ی تصویر دوربین

۱. ابتدا گره‌ی واقعی تصویر دوربین را پیدا کنید (درایور `uvcvideo` دو گره می‌سازد؛ **همیشه گره‌ی اول** زیر نام `Arducam B0495` گره‌ی تصویر است و گره‌ی دوم متادیتاست):

```bash
v4l2-ctl --list-devices
```

۲. استریم را به لپ‌تاپ بفرستید (اگر در خروجی بالا گره‌ی اول `/dev/video0` بود، `--device /dev/video0` بگذارید):

```bash
cd ~/projects/real_time_cam
uv run xerox-cam-push \
  --mediamtx-host <LAPTOP_IP> \
  --device /dev/video1 \
  --resolution 960x600 \
  --fps-hz 30 \
  --bitrate-kbps 2000 \
  --encoder software_x264
```

> **اگر دوربین روی بدنه سر و ته بسته شده است (چرخش ۱۸۰ درجه روی خود استریم):**
> یا از دکمه‌ی **«چرخش تصویر»** بالای صفحه‌ی وب استفاده کنید (بدون بار اضافی روی CPU رزبری)، یا در GStreamer المان `videoflip video-direction=180` را قرار دهید:
> ```bash
> gst-launch-1.0 -e v4l2src device=/dev/video1 do-timestamp=true ! video/x-raw,format=YUY2,width=960,height=600 ! videorate drop-only=true max-rate=30 ! video/x-raw,framerate=30/1 ! queue max-size-buffers=2 leaky=downstream ! videoconvert ! video/x-raw,format=I420 ! videoflip video-direction=180 ! x264enc tune=zerolatency speed-preset=ultrafast sliced-threads=true bframes=0 bitrate=2000 key-int-max=30 ! video/x-h264,profile=baseline ! h264parse config-interval=-1 ! rtspclientsink location=rtsp://<LAPTOP_IP>:8554/cam protocols=tcp latency=0
> ```

### گام ۴ — روی Raspberry Pi (ترمینال SSH ۲): اجرای `mavlink-routerd`

بسته به نرخ باود پورت سریال روی FC (معمولاً `115200` یا `921600`):

```bash
mavlink-routerd -e <LAPTOP_IP>:14550 /dev/ttyAMA4:115200
```

*(در صورت اتصال کنترلر پرواز با کابل USB به Pi، به جای `/dev/ttyAMA4:115200` بنویسید `/dev/ttyACM0:115200`.)*

### گام ۵ — باز کردن ایستگاه زمینی در مرورگر لپ‌تاپ

آدرس زیر را در مرورگر باز کنید:

```text
http://127.0.0.1:8080
```

- آدرس پیش‌فرض WHEP به صورت خودکار `http://127.0.0.1:8889/cam/whep` پر می‌شود.
- نشانگر ویدیو به **«پخش زنده»** و نشانگر پنل تله‌متری به **«متصل»** (سبز) تغییر می‌کند.
- با دکمه‌های بالای صفحه می‌توانید تصویر را در گام‌های `90°` بچرخانید یا تمام‌صفحه کنید.

---

## ۵. فعال‌سازی نرخ استریم تله‌متری روی UART (در صورت خط تیره ماندن زوایا)

در ArduPilot پورت‌های سخت‌افزاری UART در شروع کار فقط `HEARTBEAT` (`1 Hz`) می‌فرستند (وضعیت `متصل` و مود پرواز دیده می‌شود، اما `Roll / Pitch / باتری` روی `—` می‌مانند) تا زمانی که ایستگاه زمینی نرخ پیام‌ها را درخواست کند.

بدون بستن `mavlink-routerd`، در یک ترمینال دیگر روی Pi این اسکریپت کوتاه را اجرا کنید تا نرخ ارسال `SYS_STATUS` (`2 Hz`)، `GLOBAL_POSITION_INT` (`5 Hz`) و `ATTITUDE` (`10 Hz`) روی رم FC فعال شود:

```bash
python3 - <<'EOF'
import socket, time
HEX = (
    "fd09000000ffbe0000000000000006080004033d48fd20000001ffbe"
    "4c00000000803f0024f4480000000000000000000000000000000000"
    "000000ff0101017b79fd20000002ffbe4c00000000f0410050c34700"
    "00000000000000000000000000000000000000ff0101016e99fd2000"
    "0003ffbe4c0000000004420050434800000000000000000000000000"
    "00000000000000ff0101017ffefd06000004ffbe4200000400010100"
    "01cdc7"
)
with socket.create_connection(("127.0.0.1", 5760), timeout=3) as s:
    s.settimeout(0.5)
    try:
        s.recv(512)
    except TimeoutError:
        pass
    s.sendall(bytes.fromhex(HEX))
    time.sleep(0.5)
print("Telemetry streams requested.")
EOF
```

*(برای دائمی شدن بدون اجرای این اسکریپت، کافی است یک‌بار در Mission Planner مقادیر `SRx_EXT_STAT=2`، `SRx_POSITION=5` و `SRx_EXTRA1=10` را برای همان پورت سریال ذخیره کنید.)*

---

## ۶. عیب‌یابی سریع (خطاهای رایج تیم)

| خطا یا نشانه | علت قطعی | راه‌حل سریع |
|---|---|---|
| `Device '/dev/videoX' is not a capture device` (`Capabilities: 0x4a00000`) | گره‌ی دوم دوربین (گره‌ی متادیتا) انتخاب شده است | `v4l2-ctl --list-devices` بزنید و **اولین** `/dev/video*` زیر نام `Arducam` را به `--device` بدهید |
| قطع شدن ناگهانی SSH (`Connection reset`) درست لحظه‌ی اجرای دوربین | تداخل نویز درگاه آبی USB 3.0 با وای‌فای `2.4 GHz` | باند هات‌اسپات/روتر را روی **`5 GHz`** بگذارید |
| `Timeout while waiting for server response` در `rtspclientsink` | اشتباه تایپی در `<LAPTOP_IP>`، خاموش بودن MediaMTX یا فایروال ویندوز | روی لپ‌تاپ `ipconfig` بگیرید و باز بودن پورت `TCP 8554` را چک کنید |
| پنل تله‌متری روی **«قطع»** می‌ماند | باود اشتباه روی UART یا بسته بودن `UDP 14550` در فایروال ویندوز | قانون فایروال بخش ۲ را اجرا کنید و نرخ باود (`115200` یا `921600`) را چک کنید |
| پنل **«متصل»** و `STABILIZE` است ولی `Roll / Pitch / باتری` خط تیره (`—`) هستند | نرخ استریم `SRx_*` روی پورت UART کنترلر پرواز صفر است | اسکریپت بیدارباش بخش ۵ را روی Pi اجرا کنید |
| خطای `Dependency "systemd" not found` هنگام ساخت `mavlink-router` | نبود هدرهای توسعه `systemd` روی Debian 13 | `sudo apt install -y systemd-dev` و اجرای دوباره‌ی `meson setup build .` |

---

## ۷. ابزارهای خط فرمان و تست‌های کیفیت کد

| دستور | توضیح |
|---|---|
| `uv run xerox-gcs --help` | اجرای سرور وب و وب‌سوکت تله‌متری روی لپ‌تاپ |
| `uv run xerox-cam-push --help` | ارسال استریم H.264 دوربین از Pi به MediaMTX |
| `uv run xerox-cam-benchmark --help` | بنچمارک مقایسه‌ای انکودرها، دما و مصرف CPU روی Pi |

پیش از ثبت هر کامیت یا باز کردن Pull Request، هر چهار چک زیر باید سبز باشند:

```bash
uv sync --locked --dev
uv run ruff format --check .
uv run ruff check .
uv run ty check
uv run pytest
```

---

## مستندات گام‌به‌گام پروژه

- [نمای کلی و معماری پروژه](docs/00-overview.md)
- [گام ۰۰ — اسکلت مخزن و زنجیره‌ی ابزار کیفیت](docs/steps/00-repo-skeleton.md)
- [گام ۰۱ — راه‌اندازی MediaMTX روی لپ‌تاپ و اولین استریم WebRTC](docs/steps/01-mediamtx-laptop.md)
- [گام ۰۲ — دوربین واقعی Pi، بنچمارک انکودر و ارسال RTSP](docs/steps/02-pi-camera-and-benchmark.md)
- [گام ۰۳ — پخش‌کننده‌ی اختصاصی WHEP تحت وب](docs/steps/03-own-whep-webpage.md)
- [گام ۰۴ — پنل تله‌متری زنده‌ی کنترلر پرواز با MAVLink](docs/steps/04-mavlink-telemetry.md)
