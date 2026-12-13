## کلاد فارسی، نسخهٔ ترمینالی ۰.۱۶.۰: گفتگوهای باز برمی‌گردند

دانلودش همان [کلاد فارسی ۱.۱۶.۰](https://github.com/229amini/ClaudeCodePersianPort/releases/tag/v1.16.0) است و نصب، هر دو میان‌بر را می‌سازد. این صفحه شمارهٔ نسخهٔ ترمینالی را ثبت می‌کند.

### تازه
- اگر برنامه را ببندید و دوباره باز کنید، گفتگوهایی که باز بودند با همان چیدمان برمی‌گردند.
- با `/rewind` یکی از پیام‌هایتان را انتخاب کنید تا گفتگو به پیش از آن برگردد و متنش دوباره در کادر نوشتن بنشیند. فایل‌هایی که Claude تغییر داده همان‌طور می‌مانند.

### رفع اشکال
- `/add-dir` پوشه را در گفتگوی تازه باز می‌کرد. حالا به همین گفتگو اجازهٔ کار با آن پوشه را می‌دهد و مدل و سطح اجازه همان می‌ماند.

> این پروژه مستقل است و به Anthropic وابسته نیست.

---
**English:** Terminal edition 0.16.0, installed by the [1.16.0](https://github.com/229amini/ClaudeCodePersianPort/releases/tag/v1.16.0) download. **New:** the conversations open at close come back, in the same layout, on the next launch; `/rewind` takes the conversation back to just before one of your messages and puts its words back in the prompt (files stay as they are). **Fixed:** `/add-dir` gives the current conversation access to the folder instead of opening it as a new conversation; model and approval level are kept.
