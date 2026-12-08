# ایستگاه زمینی کوادکوپتر XeroxUAV (`real-time-cam`)

ایستگاه زمینی تحت‌وب و کم‌تأخیر تیم کوادکوپتر **XeroxUAV** برای **پخش زنده‌ی تصویر دوربین (`WebRTC / WHEP`)**، **تله‌متری بلادرنگ پرواز با افق مصنوعی و پنل قابل‌سفارشی‌سازی (`MAVLink 2`)**، **کالیبراسیون سریع قطب‌نما (`Reset Compass 0° N`)**، **تنظیم ایمن پارامترهای کنترلر پرواز (`ArduCopter`)** و **کنسول زنده‌ی لاگ‌های پروازی (`STATUSTEXT`)**.

> **قوانین طلایی ایمنی (حتماً پیش از هر تست بخوانید):**
> ۱. در تمام تست‌های آزمایشگاهی، دیباگ نرم‌افزار و تغییر پارامتر روی میز کار، **ملخ‌ها باید به‌صورت فیزیکی از روی موتورها باز شده باشند.**
> ۲. پایه‌های GPIO روی Raspberry Pi **فقط منطق `3.3V`** دارند؛ هرگز پین `5V` یا `4V5` را به پایه‌های سیگنال GPIO وصل نکنید.
> ۳. سرور به‌صورت پیش‌فرض در حالت **فقط‌خواندنی (`Read-Only`)** بالا می‌آید و بدون فلگ صریح `--enable-param-writes`، وضعیت `DISARMED` و تأیید باز بودن ملخ‌ها هیچ پارامتری را روی حافظه‌ی کنترلر پرواز نمی‌نویسد.

---

## معماری کلی سامانه

```text
                       [ Raspberry Pi 4 (روی پرنده) ]                          [ لپ‌تاپ ایستگاه زمینی ]

  Arducam B0495 ──USB3──► GStreamer (x264enc) ──RTSP :8554──► MediaMTX ──WebRTC/WHEP :8889──┐
                                                                                            ├──► مرورگر وب (آفلاین/لوکال)
  SpeedyBee F405 ◄─UART4─► mavlink-routerd   ◄─UDP :14550──► xerox-gcs ──HTTP/WS :8080──────┘    • Live Ops + HUD + Attitude
   (ArduCopter)   GPIO 8/9                   (دو طرفه)        (FastAPI)                          • Parameters + Current FC Box
                                                                                                 • FC Logs + Reset Compass
```

رابط وب به‌صورت **۱۰۰٪ آفلاین و بدون هیچ وابستگی به اینترنت، فونت خارجی یا CDN** طراحی شده است تا در محیط میدان پرواز یا شبکه‌ی محلی بسته بدون هیچ مکثی بارگذاری شود.

---

## ۱. اجرای سریع بدون سخت‌افزار (حالت شبیه‌ساز `--demo`)

برای مشاهده و تست تمام قابلیت‌های ظاهری و منطقی ایستگاه زمینی روی لپ‌تاپ (بدون نیاز به Raspberry Pi، دوربین یا فلایت‌کنترلر):

```powershell
git clone https://github.com/parsaahady/configurator.git
cd configurator
uv sync --locked --dev
uv run xerox-gcs --demo
```

سپس در مرورگر آدرس `http://127.0.0.1:8080` را باز کنید. در حالت `--demo`:
- تله‌متری شبیه‌سازی‌شده با نرخ `10 Hz` پخش می‌شود و **شماتیک افق مصنوعی (`Attitude`)**، **نوار ارتفاع (`ALT`)**، **نوار سرعت (`SPD`)** و **نوار سمت (`HDG`)** به‌صورت زنده حرکت می‌کنند.
- دکمه‌ی **`Edit`** بالای پنل `Flight Telemetry` امکان انتخاب و فیلتر کردن **۳۵ فیلد پروازی** را می‌دهد.
- دکمه‌ی **`Reset Compass (0° N)`** با دو بار کلیک، زاویه‌ی سمت شبیه‌ساز را فوراً روی `0° N` قفل می‌کند و پیام تأیید را در کنسول `FC Logs` ثبت می‌کند.
- در تب **`Parameters`** تمام پارامترهای مجاز به همراه باکس **`Current on FC`** قابل مشاهده و تست نوشتن هستند.

> **نکته مهم روی ویندوز (جلوگیری از اجرای پروسه‌ی قدیمی روی پورت `8080`):**
> ویندوز اجازه می‌دهد دو پروسه‌ی پایتون هم‌زمان روی `127.0.0.1:8080` گوش بدهند و درخواست‌های مرورگر را به پروسه‌ی قدیمی‌تر بفرستد! پیش از اجرای مجدد مطمئن شوید ترمینال قبلی `xerox-gcs` بسته شده است (یا با `Get-NetTCPConnection -LocalPort 8080` بررسی کنید) و یک بار با `Ctrl + Shift + R` صفحه را رفرش کنید. سرور هدر `Cache-Control: no-store` هم ارسال می‌کند تا فایل‌های استاتیک کش نشوند.

---

## ۲. راهنمای امکانات رابط کاربری ایستگاه زمینی

ایستگاه زمینی دارای ۳ بخش اصلی در نوار بالای صفحه است که جابه‌جایی بین آن‌ها هیچ وقفه‌ای در پخش ویدیو یا وب‌سوکت تله‌متری ایجاد نمی‌کند:

### الف) تب `Live Ops` — عملیات زنده، HUD و تله‌متری قابل‌سفارشی‌سازی
1. **پخش زنده‌ی دوربین (`WHEP`) و نوارهای پروازی (`OSD HUD`):**
   - اتصال مستقیم WebRTC به `MediaMTX`، نمایش رزولوشن دیکودشده، دکمه‌ی تمام‌صفحه و چرخش تصویر (`0° / 90° / 180° / 270°`) در سمت مرورگر بدون تحمیل بار پردازشی به CPU رزبری‌پای.
   - نوار متحرک ارتفاع نسبی در لبه‌ی چپ (`ALT · m`)، نوار سرعت زمینی در لبه‌ی راست (`SPD · m/s`) و نوار قطب‌نما در پایین تصویر (`HDG`).
2. **گیج زنده‌ی افق مصنوعی (`Attitude`) و باتری (`Battery`):**
   - افق مصنوعی برداری (SVG) با نمایش هم‌زمان زاویه‌ی `Roll` و `Pitch`، خطوط درجه‌بندی نردبان Pitch (`±10°`, `±20°`, `±30°`)، اشاره‌گر Roll و خوانش دیجیتال لحظه‌ای `R / P` در زیر گیج.
   - گیج حلقوی درصد شارژ و ولتاژ لحظه‌ای باتری با تغییر رنگ هشداردهنده در سطوح بحرانی.
3. **پنل `Flight Telemetry` با ۳۵ فیلد پروازی و دکمه‌ی `Edit`:**
   - بک‌اند ۱۰ پیام استاندارد MAVLink 2 را به واحدهای مهندسی SI تبدیل می‌کند: `HEARTBEAT`، `SYS_STATUS`، `BATTERY_STATUS`، `ATTITUDE`، `GLOBAL_POSITION_INT`، `VFR_HUD`، `GPS_RAW_INT`، `VIBRATION`، `RC_CHANNELS` و `NAV_CONTROLLER_OUTPUT`.
   - با زدن دکمه‌ی **`Edit`** در بالای پنل تله‌متری، می‌توانید دقیقاً انتخاب کنید کدام فیلدها روی صفحه نمایش داده شوند. فیلدها در **۶ دسته‌ی تخصصی** گروه‌بندی شده‌اند:
     - **Flight & Mode:** مود پروازی، وضعیت سیستم (`STANDBY / ACTIVE`)، تراتل (`%`)، بار پردازنده‌ی FC (`CPU Load %`).
     - **Attitude & Rates:** زوایای `Roll / Pitch / Yaw` و نرخ‌های چرخش زاویه‌ای `Roll / Pitch / Yaw Rate (°/s)`.
     - **Speed & Altitude:** ارتفاع نسبی (`Rel Alt`)، ارتفاع از سطح دریا (`AMSL Alt`)، سرعت زمینی، سرعت هوایی، نرخ صعود (`Climb Rate`) و مؤلفه‌های سرعت برداری `Vn / Ve / Vd`.
     - **GNSS & Navigation:** نوع قفل ماهواره (`NO_FIX` تا `RTK_FIXED`)، تعداد ماهواره‌ها (`Satellites`)، دقت افقی (`HDOP`)، مختصات `Lat, Lon`، **فاصله‌ی افقی لحظه‌ای تا نقطه‌ی خانه (`Home Dist`)**، فاصله تا Waypoint و خطای ارتفاع کنترلر (`Alt Error`).
     - **Power & Propulsion:** جریان لحظه‌ای (`Current A`)، توان مصرفی (`Power W`)، ظرفیت مصرف‌شده (`Consumed mAh`) و درصد باقی‌مانده باتری.
     - **Vibration & Link Health:** شتاب لرزش بدنه در سه محور (`Vibe X / Y / Z` بر حسب `m/s²`)، شمارنده‌ی اشباع شتاب‌سنج (`Accel Clips`)، قدرت سیگنال رادیو (`RC RSSI %`)، اتلاف بسته‌های MAVLink (`Packet Loss %`) و سن آخرین ضربان قلب (`HB Age`).
   - سه پریست آماده (**`Default`**، **`All`**، **`Minimal`**) برای تغییر سریع چینش وجود دارد و انتخاب‌های اپراتور در `localStorage` مرورگر ذخیره می‌شود.
4. **دو دکمه‌ی عملیاتی ایمن در حالت `DISARMED` (پایین پنل تله‌متری و بالای تب `Parameters`):**
   - **`Silence Buzzer · Soft-Reset` (`POST /api/fc/soft-reset`):** با تأیید دو مرحله‌ای، در وضعیت `DISARMED` یک Soft-Reset سریع (`MAV_CMD_PREFLIGHT_REBOOT_SHUTDOWN`) به فلایت‌کنترلر می‌فرستد تا تایمر ۱۰ دقیقه‌ای بوق بیکاری اسپیدکنترلر (`ESC Inactivity Beacon`) فوراً صفر و ساکت شود؛ سپس بک‌اند به‌محض بالا آمدن مجدد FC ری‌بوت را از روی `time_boot_ms` و وضعیت `BOOT` تشخیص داده و تمام استریم‌های UART را بدون فریز شدن دیتا و بدون نیاز به ریست کردن Raspberry Pi دوباره بیدار می‌کند.
   - **`Reset Compass (0° N)` (`POST /api/fc/compass-reset`):** فرمان استاندارد **`MAV_CMD_FIXED_MAG_CAL_YAW` (`42006`)** را با زاویه‌ی مرجع `0°` (دماغه‌ی پرنده رو به شمال) و مختصات زنده‌ی GPS (یا مختصات مرجع تهران `35.8012° N, 51.3947° E` در فضای بسته) ارسال می‌کند تا بدون ری‌بوت شدن FC، آفست قطب‌نما تنظیم شود.

### ب) تب `Parameters` — تنظیم ایمن پارامترهای ArduCopter
- نمایش فهرست مجاز پارامترهای کاربردی (`configs/tunable_params.toml`) در **۵ دسته‌ی پروازی**: مودها، ناوبری و Loiter، بازگشت به خانه و Geofence، Failsafeهای باتری/رادیو، و **کنترل بازر و صدا (`NTF_BUZZ_TYPES` و `NTF_BUZZ_VOLUME`)** برای بی‌صدا کردن یا تنظیم صدای بازر خودِ FC.
- **باکس اختصاصی `Current on FC` داخل هر کارت:** مقدار فعلی خوانده‌شده از فلایت‌کنترلر را در یک کپسول مجزا به همراه واحد و برچسب فارسی گزینه‌ی فعال نمایش می‌دهد. اگر کاربر مقدار ورودی را تغییر دهد ولی هنوز ذخیره نکرده باشد، کادر کارت به رنگ کهربایی درمی‌آید.
- **۵ قفل ایمنی پیش از نوشتن (`PUT /api/params/{id}`):**
  1. فعال بودن فلگ سرور `--enable-param-writes` (یا حالت `--demo`).
  2. وضعیت لینک `ONLINE`.
  3. وضعیت موتورها `DISARMED`.
  4. روشن بودن سوئیچ تأیید باز بودن ملخ‌ها توسط اپراتور.
  5. قفل تک‌پروازی (`Single-Flight Lock`)، ذخیره‌ی خودکار نسخه‌ی پشتیبان قبل از نوشتن در `logs/pre_write_backup.local.json`، تأیید رفت‌وبرگشت با پیام `PARAM_VALUE` از خود FC، و ثبت کامل در لاگ ممیزی `logs/param_writes.jsonl`.

### ج) تب `FC Logs` — کنسول بلادرنگ پیام‌های کنترلر پرواز (`STATUSTEXT`)
- دریافت زنده‌ی تمام پیام‌های متنی ArduPilot از طریق وب‌سوکت `/ws/logs` به همراه بازسازی استاندارد پیام‌های چندتکه‌ای MAVLink 2.
- فیلتر بر اساس سطح اهمیت (`All`, `Critical / Error`, `Warning`, `Notice`, `Info`)، جستجوی لحظه‌ای کلیدواژه‌ها (مانند `PreArm`, `EKF`, `Compass`, `Failsafe`)، اسکرول خودکار، شمارنده‌ی پیام‌های خوانده‌نشده روی تب، پاک‌سازی بافر و خروجی گرفتن مستقیم فایل `.log`.

---

## ۳. پیش‌نیازها، شبکه و پایدارسازی وای‌فای Raspberry Pi

1. **الزام وای‌فای `5 GHz`:** دوربین `Arducam B0495` روی درگاه آبی **USB 3.0** کار می‌کند. پورت USB 3.0 روی باند `2.4 GHz` نویز الکترومغناطیسی ایجاد می‌کند؛ هات‌اسپات یا روتر را حتماً روی باند **`5 GHz`** تنظیم کنید.
2. **خاموش کردن دائمی `Wi-Fi Power Save` روی Raspberry Pi (بسیار مهم برای جلوگیری از قطع RTSP):**
   تراشه‌ی وای‌فای رزبری‌پای (`brcmfmac`) به‌طور پیش‌فرض وارد حالت ذخیره‌ی انرژی می‌شود و باعث خطای `Timeout while waiting for server response` در `rtspclientsink` می‌گردد. یک بار روی Pi اجرا کنید:
   ```bash
   sudo iw dev wlan0 set power_save off
   sudo tee /etc/NetworkManager/conf.d/wifi-powersave-off.conf >/dev/null <<'EOF'
   [connection]
   wifi.powersave = 2
   EOF
   ```
3. **پیدا کردن IP لپ‌تاپ (`<LAPTOP_IP>`):** در PowerShell لپ‌تاپ بزنید:
   ```powershell
   ipconfig | Select-String "IPv4"
   ```
   *(هرگز IP واقعی شبکه‌ی خصوصی را داخل فایل‌های مخزن هاردکد یا کامیت نکنید — تست‌های خودکار پروژه آن را مسدود می‌کنند.)*
4. **باز کردن پورت‌ها در فایروال ویندوز (فقط بار اول — PowerShell با Run as Administrator):**
   ```powershell
   New-NetFirewallRule -DisplayName "XeroxUAV MAVLink UDP 14550" -Direction Inbound -Protocol UDP -LocalPort 14550 -Action Allow
   New-NetFirewallRule -DisplayName "XeroxUAV MediaMTX RTSP 8554" -Direction Inbound -Protocol TCP -LocalPort 8554 -Action Allow
   New-NetFirewallRule -DisplayName "XeroxUAV MediaMTX WHEP 8889" -Direction Inbound -Protocol TCP -LocalPort 8889 -Action Allow
   New-NetFirewallRule -DisplayName "XeroxUAV MediaMTX ICE 8189"  -Direction Inbound -Protocol UDP -LocalPort 8189  -Action Allow
   ```

### جدول پورت‌ها و اندپوینت‌های سامانه

| سرویس / مسیر | پروتکل و پورت | محل اجرا | کاربرد |
|---|---|---|---|
| `MediaMTX RTSP` | `TCP 8554` | لپ‌تاپ | دریافت استریم H.264 از Raspberry Pi (`rtsp://<LAPTOP_IP>:8554/cam`) |
| `MediaMTX WHEP` | `TCP 8889` | لپ‌تاپ | تحویل WebRTC به مرورگر (`http://127.0.0.1:8889/cam/whep`) |
| `MediaMTX ICE` | `UDP 8189` | لپ‌تاپ | کانال رسانه WebRTC در شبکه‌ی محلی بدون نیاز به STUN و اینترنت |
| `xerox-gcs` | `TCP 8080` | لپ‌تاپ | رابط وب، `/ws/telemetry`، `/ws/logs`، `/api/params` و `/api/fc/compass-reset` |
| `MAVLink Link` | `UDP 14550` | لپ‌تاپ ⇄ Pi | تبادل دوطرفه‌ی تله‌متری، پارامترها و فرمان قطب‌نما با `mavlink-routerd` |

---

## ۴. سیم‌کشی و آماده‌سازی یک‌بارمصرف روی Raspberry Pi

### الف) سیم‌کشی UART بین `SpeedyBee F405` و `Raspberry Pi 4` (`UART4`)

از واحد سخت‌افزاری `PL011` روی **`UART4`** استفاده می‌کنیم:

| نقش روی Raspberry Pi | شماره BCM | شماره پین فیزیکی هدر ۴۰ پین | اتصال به پَدِ روی FC |
|---|---|---|---|
| فرستنده Pi (`TXD4`) | **`GPIO 8`** | **پین فیزیکی `24`** | پَدِ **`RX`** (ضربدری) |
| گیرنده Pi (`RXD4`) | **`GPIO 9`** | **پین فیزیکی `21`** | پَدِ **`TX`** (ضربدری) |
| زمین مشترک (`GND`) | — | پین فیزیکی **`6`**، **`20`** یا **`25`** | پَدِ **`G`** |

فعال‌سازی `UART4` روی Raspberry Pi (فقط بار اول):

```bash
sudo sed -i 's/^dtparam=spi=on/#dtparam=spi=on/' /boot/firmware/config.txt
grep -qxF 'dtoverlay=uart4' /boot/firmware/config.txt || echo 'dtoverlay=uart4' | sudo tee -a /boot/firmware/config.txt
sudo usermod -aG dialout,video $USER
sudo reboot
```

بررسی ساخته شدن `/dev/ttyAMA4`:

```bash
ls -l /dev/ttyAMA4 && pinctrl get 8,9
```

### ب) نصب پیش‌نیازهای GStreamer و ساخت `mavlink-routerd` روی Pi (فقط بار اول)

```bash
sudo apt update
sudo apt install -y v4l-utils gstreamer1.0-tools \
  gstreamer1.0-plugins-base gstreamer1.0-plugins-good \
  gstreamer1.0-plugins-bad gstreamer1.0-plugins-ugly gstreamer1.0-rtsp \
  git meson ninja-build pkg-config gcc g++ systemd systemd-dev

git clone https://github.com/mavlink-router/mavlink-router.git ~/mavlink-router
cd ~/mavlink-router
git submodule update --init --recursive
meson setup build .
ninja -C build
sudo ninja -C build install
```

---

## ۵. راه‌اندازی کامل سامانه هنگام تست عملیاتی

### گام ۱ — روی لپ‌تاپ (ترمینال ۱): اجرای `MediaMTX`

```powershell
cd C:\path\to\configurator
.\bin\mediamtx.exe .\configs\mediamtx.yml
```

### گام ۲ — روی لپ‌تاپ (ترمینال ۲): اجرای بک‌اند `xerox-gcs`

- حالت ایمن فقط‌خواندنی (تله‌متری کامل + لاگ زنده + ریست قطب‌نما فعال؛ نوشتن پارامتر قفل):
  ```powershell
  uv run xerox-gcs --mavlink udpin:0.0.0.0:14550
  ```
- حالت تنظیم پارامتر روی میز تست (باز کردن قفل نوشتن پارامترهای مجاز در وضعیت `DISARMED`):
  ```powershell
  uv run xerox-gcs --mavlink udpin:0.0.0.0:14550 --enable-param-writes
  ```

> **بیدارسازی خودکار استریم‌های تله‌متری (`Auto Stream Wake-up`):**
> به‌محض دریافت اولین `HEARTBEAT` از کنترلر پرواز، `PymavlinkLink` به‌طور خودکار بسته‌ی `HEARTBEAT` ایستگاه زمینی، درخواست پایه و ۹ فرمان `MAV_CMD_SET_MESSAGE_INTERVAL` را با نرخ بهینه (`ATTITUDE` با `10 Hz`، موقعیت و HUD با `5 Hz`، سلامت باتری/GPS/لرزش/RC با `2 Hz`) به FC می‌فرستد و زنده بودن جریان `ATTITUDE` را به‌صورت مستمر پایش می‌کند؛ بنابراین دیگر نیازی به اجرای اسکریپت دستی بیدارباش روی Pi نیست.

### گام ۳ — روی Raspberry Pi (ترمینال SSH ۱): ارسال تصویر دوربین

۱. پیدا کردن اولین گره‌ی ویدیویی زیر نام `Arducam B0495`:

```bash
v4l2-ctl --list-devices
```

۲. ارسال استریم H.264 کم‌تأخیر به لپ‌تاپ:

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

### گام ۴ — روی Raspberry Pi (ترمینال SSH ۲): اجرای `mavlink-routerd`

```bash
mavlink-routerd -e <LAPTOP_IP>:14550 /dev/ttyAMA4:115200
```

*(در صورت اتصال USB مستقیم به FC، از `/dev/ttyACM0:115200` استفاده کنید.)*

### گام ۵ — باز کردن ایستگاه زمینی در مرورگر

آدرس `http://127.0.0.1:8080` را باز کنید. ویدیو، افق مصنوعی، ۳۵ فیلد تله‌متری، پارامترها و لاگ‌های FC آماده‌ی کار هستند.

---

## ۶. عیب‌یابی سریع (خطاهای رایج تیم)

| خطا یا نشانه | علت قطعی | راه‌حل سریع |
|---|---|---|
| `Device '/dev/videoX' is not a capture device` | گره‌ی دوم دوربین (گره‌ی متادیتا) انتخاب شده است | `v4l2-ctl --list-devices` بزنید و **اولین** `/dev/video*` زیر نام `Arducam` را بدهید |
| `Timeout while waiting for server response` در `rtspclientsink` | فعال بودن `power_save` وای‌فای رزبری‌پای، خاموش بودن MediaMTX یا فایروال ویندوز | `sudo iw dev wlan0 set power_save off` روی Pi، بررسی آداپتور `5V/3A` و باز بودن `TCP 8554` روی لپ‌تاپ |
| قطع شدن SSH لحظه‌ی روشن شدن دوربین | تداخل نویز USB 3.0 با وای‌فای `2.4 GHz` | اتصال به شبکه‌ی وای‌فای **`5 GHz`** |
| پنل تله‌متری روی `Offline` می‌ماند | بسته بودن `UDP 14550` در فایروال ویندوز یا باود اشتباه سریال | اجرای دستور فایروال بخش ۳ و تطبیق نرخ باود (`115200` یا `921600`) با `SERIALx_BAUD` روی FC |
| پس از آپدیت کد، ظاهر قدیمی در مرورگر دیده می‌شود | باز ماندن پروسه‌ی قبلی `xerox-gcs` روی پورت `8080` در ویندوز | بستن تمام پنجره‌های قبلی `xerox-gcs` و رفرش کامل صفحه با `Ctrl + Shift + R` |
| غیرفعال بودن دکمه‌ی ذخیره‌ی پارامتر در تب `Parameters` | یکی از قفل‌های ایمنی باز نشده است | اجرای سرور با `--enable-param-writes`، اطمینان از `DISARMED` بودن FC و روشن کردن سوئیچ باز بودن ملخ‌ها |

---

## ۷. ابزارهای خط فرمان و چک‌های کیفیت کد

| دستور | توضیح |
|---|---|
<<<<<<< HEAD
| `uv run xerox-gcs --help` | اجرای سرور ایستگاه زمینی (وب، تله‌متری، پارامترها، قطب‌نما، لاگ FC و هماهنگ‌ساز دوربین) |
| `uv run xerox-cam-agent --help` | سرویس پس‌زمینه‌ی هوشمند دوربین روی Raspberry Pi (مصرف ۰٪ در بیکاری، اجرای خودکار بدون SSH) |
| `uv run xerox-cam-push --help` | ارسال استریم دستی کم‌تأخیر H.264 دوربین از Raspberry Pi به MediaMTX با عیب‌یاب فارسی |
=======
| `uv run xerox-gcs --help` | اجرای سرور ایستگاه زمینی (وب، تله‌متری، پارامترها، قطب‌نما و لاگ FC) |
| `uv run xerox-cam-push --help` | ارسال استریم کم‌تأخیر H.264 دوربین از Raspberry Pi به MediaMTX |
>>>>>>> d4eeaededba28d48d307ee72405267c4c6fccfdd
| `uv run xerox-cam-benchmark --help` | بنچمارک مقایسه‌ای انکودرها، دما و مصرف پردازنده روی Raspberry Pi |

پیش از ثبت هر کامیت یا باز کردن Pull Request، هر چهار چک زیر باید بدون خطا سبز باشند:

```bash
uv sync --locked --dev
uv run ruff format --check .
uv run ruff check .
uv run ty check
uv run pytest
```

---

## مستندات تکمیلی پروژه

<<<<<<< HEAD
- [راهنمای جامع ایجنت خودکار دوربین، عیب‌یابی و اجرای بدون SSH](docs/camera-agent-and-runbook-fa.md)
=======
>>>>>>> d4eeaededba28d48d307ee72405267c4c6fccfdd
- [نمای کلی و معماری پروژه](docs/00-overview.md)
- [گام ۰۰ — اسکلت مخزن و زنجیره‌ی ابزار کیفیت](docs/steps/00-repo-skeleton.md)
- [گام ۰۱ — راه‌اندازی MediaMTX روی لپ‌تاپ و اولین استریم WebRTC](docs/steps/01-mediamtx-laptop.md)
- [گام ۰۲ — دوربین واقعی Pi، بنچمارک انکودر و ارسال RTSP](docs/steps/02-pi-camera-and-benchmark.md)
- [گام ۰۳ — پخش‌کننده‌ی اختصاصی WHEP تحت وب](docs/steps/03-own-whep-webpage.md)
- [گام ۰۴ — پنل تله‌متری زنده‌ی کنترلر پرواز با MAVLink](docs/steps/04-mavlink-telemetry.md)
