# ربات تلگرام نبض نیوز

ربات خبرهای تازه را از RSS شش منبع خبری دریافت می‌کند و در کانال @NabzNews024 منتشر می‌کند. GitHub Actions هر ۵ دقیقه یک‌بار آن را اجرا می‌کند؛ زمان‌بندی GitHub ممکن است با تأخیر انجام شود.

## منابع پیش‌فرض

| منبع | نشانی RSS |
|---|---|
| ایرنا | https://www.irna.ir/rss |
| باشگاه خبرنگاران جوان | https://www.yjc.ir/fa/rss/allnews |
| تابناک | https://www.tabnak.ir/fa/rss/allnews |
| ایسنا | https://www.isna.ir/rss |
| مهر | https://www.mehrnews.com/rss |
| خبرآنلاین | https://www.khabaronline.ir/rss |

## فایل‌ها

- main.py: دریافت RSS، حذف تکراری‌ها و ارسال تلگرام
- requirements.txt: وابستگی‌های Python
- .github/workflows/news.yml: اجرای خودکار هر ۵ دقیقه
- .github/workflows/tests.yml: اجرای تست‌ها هنگام تغییر کد
- data/nabz_news.db: پایگاه داده ضدتکرار؛ پس از اجرا در مخزن ذخیره می‌شود
- .env.example: نمونه تنظیمات محلی
- tests/test_main.py: تست‌های آفلاین

## تنظیم GitHub

1. ربات را در کانال @NabzNews024 ادمین کن و اجازه ارسال پیام بده.
2. به Settings → Secrets and variables → Actions → New repository secret برو.
3. یک Secret با نام BOT_TOKEN بساز و توکن BotFather را در آن قرار بده. توکن را داخل کد یا چت منتشر نکن.
4. در Settings → Actions → General → Workflow permissions گزینه Read and write permissions را فعال و ذخیره کن.
5. از تب Actions، گردش‌کار Nabz News Bot را انتخاب و Run workflow را اجرا کن.

متغیر CHANNEL_ID اختیاری است؛ اگر آن را نسازی، مقدار پیش‌فرض @NabzNews024 استفاده می‌شود.

## رفتار اجرای اول و ضدتکرار

اولین باری که هر منبع با موفقیت خوانده شود، خبرهای فعلی آن فقط در پایگاه داده ثبت می‌شوند و به کانال ارسال نمی‌شوند. از اجرای بعدی فقط خبرهای جدید منتشر می‌شوند. اگر منبعی موقتاً قطع باشد، وضعیت آن منبع تغییر نمی‌کند و بعداً دوباره بررسی می‌شود.

برای هر منبع در هر اجرا حداکثر ۵ خبر تازه در یک پیام گروهی ارسال می‌شود. شناسه خبرها فقط پس از تأیید موفقیت تلگرام ثبت می‌شود. فایل data/nabz_news.db را حذف نکن؛ حافظه ضدتکرار ربات است.

## اجرای تست‌ها

    python -m pip install -r requirements.txt
    python -m unittest discover -s tests -v

تست‌ها آفلاین هستند و پیام واقعی به تلگرام نمی‌فرستند. موفقیت تست آفلاین به‌تنهایی دسترسی زنده به RSS یا توکن تلگرام را تضمین نمی‌کند.

## تنظیم فیدهای دلخواه

متغیر RSS_FEEDS اختیاری است و قالب آن Name|URL,Name|URL است. نمونه:

    RSS_FEEDS=ایرنا|https://www.irna.ir/rss,ایسنا|https://www.isna.ir/rss

توکن فقط باید در GitHub Secret با نام BOT_TOKEN باشد.
