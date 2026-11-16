# قدم ۰۴ — پنل تله‌متری زنده‌ی FC با MAVLink

> **قانون ملخ:** در تمام کارهای روی میز، ملخ‌ها باید **باز** باشند.
>
> **این قدم فقط می‌خواند.** بک‌اند هیچ بسته‌ای به FC نمی‌فرستد: نه heartbeat، نه فرمان، نه تغییر پارامتر.

## ۱. تصویر کلی

```
FC (ArduPilot) --UART--> Raspberry Pi (mavlink-router) --WiFi / UDP 14550--> Laptop
                                                                               |
                                              xerox-gcs (pymavlink -> FastAPI) |
                                                                               v
                                                Browser: ws://.../ws/telemetry (10 Hz)
```

- **FC** داده‌اش را با پروتکل MAVLink روی یک پورت سریال (UART) بیرون می‌دهد.
- **mavlink-router** روی Pi مثل پستچی است: هر بسته‌ای را که از سیم سریال می‌گیرد، بدون تغییر، با UDP روی WiFi برای لپ‌تاپ می‌فرستد.
- **xerox-gcs** روی لپ‌تاپ بسته‌ها را می‌خواند، به واحدهای SI تبدیل می‌کند و ده بار در ثانیه با WebSocket به مرورگر می‌دهد.
- ویدیو (MediaMTX) و تله‌متری دو مسیر جدا هستند؛ خرابی یکی دیگری را از کار نمی‌اندازد.

## ۲. فایل‌های این قدم

| لایه | فایل | کار |
|---|---|---|
| domain | `domain/telemetry.py` | `VehicleSnapshot`، `LinkState`، `TelemetryFrame`، قانون `compute_link_state` |
| domain | `domain/ports.py` | `VehicleLinkPort` (قرارداد هر لینک) |
| application | `application/vehicle_monitor.py` | ساخت فریم ۱۰ هرتزی و پخش بین مشترک‌ها |
| infrastructure | `infrastructure/mavlink/telemetry_decoder.py` | تنها جایی که واحدهای خام MAVLink را می‌شناسد |
| infrastructure | `infrastructure/mavlink/pymavlink_link.py` | thread خواندن از UDP |
| infrastructure | `infrastructure/mavlink/fake_link.py` | لینک ساختگی برای تست و حالت demo |
| presentation | `presentation/api/` | FastAPI: `/api/health`، `/ws/telemetry`، سرو صفحه‌ی وب، دستور `xerox-gcs` |
| presentation | `presentation/web/js/telemetry-*.js` | کلاینت WebSocket و نمایش پنل |
| configs | `configs/mavlink-router.conf.example` | کانفیگ نمونه‌ی router روی Pi |

## ۳. اجرا بدون سخت‌افزار (حالت demo)

اول این را امتحان کن تا مطمئن شوی بک‌اند و صفحه سالم‌اند. در پوشه‌ی ریپو:

```bash
uv sync --locked --dev
uv run xerox-gcs --demo
```

خروجی مورد انتظار:

```
INFO:     Uvicorn running on http://127.0.0.1:8080 (Press CTRL+C to quit)
```

مرورگر را روی `http://127.0.0.1:8080` باز کن. نشانه‌ی موفقیت: نشان سبز «متصل»، مود `DEMO`، و عددهای Roll و Pitch که آرام تکان می‌خورند. با `Ctrl+C` متوقفش کن.

بخش ویدیو تا وقتی MediaMTX روشن نباشد «خطای ارتباط» نشان می‌دهد؛ طبیعی است.

## ۴. اجرا با FC واقعی

### ۴-۱. تنظیم پورت سریال FC (یک بار، با Mission Planner و کابل USB)

ملخ‌ها باز. روی پورت TELEM که به Pi وصل می‌شود (مثلاً TELEM2 که معمولاً `SERIAL2` است؛ برای برد خودت در مستندات ArduPilot چک کن):

| پارامتر | مقدار | معنی |
|---|---|---|
| `SERIAL2_PROTOCOL` | `2` | MAVLink 2 |
| `SERIAL2_BAUD` | `921` | یعنی 921600 بیت بر ثانیه |

بعد FC را یک بار خاموش و روشن کن. این تغییر را خودت با Mission Planner می‌دهی؛ نرم‌افزار ما هیچ پارامتری نمی‌نویسد.

### ۴-۲. سیم‌کشی FC به Pi

| FC (پورت TELEM) | Raspberry Pi |
|---|---|
| TX | GPIO15 / RXD (پین ۱۰) |
| RX | GPIO14 / TXD (پین ۸) |
| GND | GND (پین ۶) |

- TX به RX و RX به TX (ضربدری): دهانِ یکی به گوشِ دیگری.
- سیم ۵ ولت پورت TELEM را به Pi وصل **نکن**. منطق هر دو طرف ۳٫۳ ولت است.

### ۴-۳. فعال‌کردن UART روی Pi

```bash
sudo raspi-config
```

`Interface Options` ← `Serial Port` ← به «login shell over serial» بگو **No** و به «serial port hardware enabled» بگو **Yes**. بعد `sudo reboot`.

بررسی: `ls -l /dev/serial0` باید یک لینک نشان بدهد.

> **تأیید نشده:** روی Pi 4، ‏`/dev/serial0` به‌طور پیش‌فرض mini-UART است که در 921600 ممکن است پایدار نباشد. اگر در پنل «بسته‌ی گم‌شده» بالا بود، یا baud را در هر دو طرف به 115200 بیاور، یا طبق مستندات رسمی Raspberry Pi با `dtoverlay=disable-bt` پورت PL011 را آزاد کن.

### ۴-۴. نصب mavlink-router روی Pi

طبق README رسمی `github.com/mavlink-router/mavlink-router`:

```bash
sudo apt install git meson ninja-build pkg-config gcc g++ systemd
git clone https://github.com/mavlink-router/mavlink-router.git
cd mavlink-router
git submodule update --init --recursive
meson setup build .
ninja -C build
sudo ninja -C build install
```

### ۴-۵. IP لپ‌تاپ

لپ‌تاپ و Pi باید روی یک شبکه‌ی WiFi باشند. در PowerShell لپ‌تاپ:

```powershell
ipconfig
```

مقدار `IPv4 Address` کارت WiFi را بردار. این IP را هرگز کامیت نکن.

### ۴-۶. تست سریع router (بدون فایل کانفیگ)

روی Pi، به‌جای `<LAPTOP_IP>` همان IP را بگذار:

```bash
mavlink-routerd -e <LAPTOP_IP>:14550 /dev/serial0:921600
```

یعنی: از `/dev/serial0` با سرعت 921600 بخوان و هر بسته را به پورت UDP 14550 لپ‌تاپ بفرست.

### ۴-۷. بازکردن پورت در فایروال ویندوز (یک بار)

PowerShell را **Run as administrator** باز کن:

```powershell
New-NetFirewallRule -DisplayName "XeroxUAV MAVLink UDP 14550" -Direction Inbound -Protocol UDP -LocalPort 14550 -Action Allow
```

### ۴-۸. اجرای بک‌اند روی لپ‌تاپ

برای FC واقعی، بک‌اند را در **PowerShell ویندوز** اجرا کن، نه داخل WSL: بسته‌ی UDP که از Pi می‌آید به‌طور پیش‌فرض وارد WSL2 نمی‌شود.

```powershell
uv run xerox-gcs --mavlink udpin:0.0.0.0:14550
```

`udpin` یعنی «گوش بده»، `0.0.0.0` یعنی روی همه‌ی کارت‌های شبکه، `14550` پورت استاندارد ایستگاه زمینی.

مرورگر: `http://127.0.0.1:8080`. نشانه‌ی موفقیت: نشان «متصل» و مود واقعی FC (مثلاً `STABILIZE`). کوادکوپتر را با دست کج کن؛ Roll و Pitch باید هم‌زمان عوض شوند.

### ۴-۹. دائمی‌کردن router روی Pi

```bash
sudo mkdir -p /etc/mavlink-router
sudo cp mavlink-router.local.conf /etc/mavlink-router/main.conf
sudo systemctl enable --now mavlink-router
systemctl status mavlink-router
```

فایل `mavlink-router.local.conf` کپی `configs/mavlink-router.conf.example` است که IP واقعی لپ‌تاپ را در آن گذاشته‌ای (git آن را نادیده می‌گیرد).

## ۵. خواندن پنل

| ردیف | منبع MAVLink | توضیح |
|---|---|---|
| وضعیت موتور، مود پرواز | `HEARTBEAT` | `ARMED` قرمز است |
| ولتاژ و شارژ باتری | `SYS_STATUS` | mV به V تبدیل شده |
| Roll، Pitch، Heading | `ATTITUDE` | رادیان به درجه در مرورگر |
| ارتفاع، سرعت، مختصات | `GLOBAL_POSITION_INT` | بدون GPS fix معتبر نیست |
| سنِ داده | بک‌اند | چند ثانیه از آخرین بسته گذشته |
| بسته‌ی گم‌شده | شماره‌ی `seq` بسته‌ها | کیفیت لینک بی‌سیم |

نشان بالای پنل:

- **متصل:** heartbeat کمتر از ۱٫۵ ثانیه پیش رسیده.
- **کُند / ناپایدار:** بین ۱٫۵ تا ۳ ثانیه heartbeat نیامده.
- **قطع:** بیش از ۳ ثانیه. عددها کم‌رنگ می‌شوند چون قدیمی‌اند.

## ۶. استفاده در پنل خودت

هر صفحه‌ای که از همین بک‌اند سرو شود می‌تواند به `/ws/telemetry` وصل شود:

```js
const socket = new WebSocket(`ws://${location.host}/ws/telemetry`);
socket.addEventListener("message", (event) => {
  const frame = JSON.parse(event.data);
  console.log(frame.link_state, frame.vehicle?.battery_voltage_v);
});
```

هر پیام یک JSON با این شکل است (ده بار در ثانیه):

```json
{
  "schema_version": 1,
  "link_state": "online",
  "data_age_s": 0.07,
  "packet_loss_percent": 0.0,
  "vehicle": {
    "is_armed": false,
    "flight_mode_name": "STABILIZE",
    "battery_voltage_v": 15.87,
    "battery_remaining_percent": 81,
    "roll_rad": 0.09,
    "pitch_rad": 0.05,
    "yaw_rad": -1.0,
    "latitude_deg": 35.8012345,
    "longitude_deg": 51.3947654,
    "relative_altitude_m": 12.3,
    "ground_speed_mps": 5.0
  }
}
```

- `vehicle` تا قبل از اولین heartbeat مقدار `null` دارد.
- هر فیلد عددی تا وقتی پیامش نرسیده `null` است.
- اگر صفحه‌ات روی پورت دیگری سرو می‌شود (مثلاً dev server)، بک‌اند را با `--allow-origin http://localhost:5173` اجرا کن؛ وگرنه اتصال رد می‌شود.

برای اضافه‌کردن یک فیلد تازه: فیلد را به `VehicleSnapshot` و `VehicleDto` اضافه کن، یک تابع decoder در `telemetry_decoder.py` بنویس و در `FIELD_DECODERS` ثبت کن، و یک ردیف به `index.html` و `telemetry-view.js` بده.

## ۷. عیب‌یابی

| نشانه | علت محتمل | بررسی |
|---|---|---|
| نشان «قطع» و همه‌ی عددها «—» | بسته‌ای به لپ‌تاپ نمی‌رسد | روی Pi: `ping <LAPTOP_IP>`؛ قانون فایروال ۴-۷؛ IP درست در router |
| router اجرا می‌شود ولی چیزی نمی‌آید | TX/RX جابه‌جا، baud ناهمسان، یا `SERIALx_PROTOCOL` اشتباه | سیم‌کشی ۴-۲ و پارامترهای ۴-۱ |
| مود و آرم هست ولی زاویه یا باتری «—» | FC آن پیام را روی این پورت نمی‌فرستد | در Mission Planner نرخ‌های `SRx_EXTRA1` (زاویه)، `SRx_EXT_STAT` (باتری)، `SRx_POSITION` (مکان) آن پورت را ببین. شماره‌ی `x` برای هر پورت **تأیید نشده** است؛ از مستندات ArduPilot چک کن |
| `OSError` هنگام شروع | پورت 14550 را برنامه‌ی دیگری گرفته (Mission Planner یا QGC) | آن برنامه را ببند |
| «بک‌اند تله‌متری در دسترس نیست» | `xerox-gcs` اجرا نیست، یا صفحه با `python -m http.server` باز شده | صفحه را از `http://127.0.0.1:8080` خودِ `xerox-gcs` باز کن |
| «بسته‌ی گم‌شده» بالا | WiFi ضعیف یا mini-UART در 921600 | یادداشت ۴-۳ |

## ۸. محدودیت‌ها و ایمنی

- بک‌اند **احراز هویت ندارد**؛ برای همین به‌طور پیش‌فرض فقط روی `127.0.0.1` گوش می‌دهد. تا اضافه‌شدن توکن، `--host 0.0.0.0` نده.
- WebSocket فقط به صفحه‌ی هم‌مبدأ (same-origin) و مبدأهای `--allow-origin` جواب می‌دهد.
- چون بک‌اند heartbeat نمی‌فرستد، FC آن را به‌عنوان GCS نمی‌شناسد و قطع‌شدن لپ‌تاپ نباید failsafe مربوط به GCS را تحریک کند. این رفتار روی FC واقعی **تأیید نشده** است.
- تست‌شده با: تست واحد و بسته‌های MAVLink واقعی روی UDP محلی. با SITL و FC واقعی هنوز تست **نشده** است.

## ۹. چک‌های کیفیت

```bash
uv run ruff format .
uv run ruff check .
uv run ty check
uv run pytest
```
