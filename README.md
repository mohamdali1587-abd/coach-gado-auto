<div dir="rtl">

# Coach Gado — أتمتة قناة يوتيوب (Faceless)

نظام كامل يبني فيديو إنقاص دهون بتمارين منزلية وينشره على يوتيوب،
بدون تدخل منك بعد الإعداد الأول. يعمل على GitHub Actions بجدولة أسبوعية،
وبكل الأدوات المجانية: Gemini، Pixabay، edge-tts، YouTube Data API.

الفيديو يطلع **private** دايمًا. إنت اللي تراجعه وتغيّر الظهور لـ Public من YouTube Studio.

## إيه اللي بيعمله بالظبط

| الخطوة | الملف | الناتج |
| --- | --- | --- |
| ١ | `generate_script.py` | سكربت إنجليزي (٤–٦ مشاهد) + عنوان + وصف + تاجات + نص الثامبنيل، عبر Gemini، ويستبعد أي موضوع اتعمل قبل كده من `history.json` |
| ٢ | `tts.py` | تعليق صوتي (edge-tts) + ملف ترجمة SRT بتوقيت الكلمات نفسه |
| ٣ | `fetch_media.py` | مقطع فيديو لكل مشهد: ستوك مجاني من Pixabay بكلمات بحث قصيرة وبفحص تاجات المقطع، أو فريم هوية بـ `brand_frames.py` |
| ٤ | `build_video.py` | فيديو ١٦:٩ (1920×1080) وفيديو ٩:١٦ (1080×1920) بترجمة محروقة وخلفية مموّهة |
| ٥ | `thumbnail.py` | ثامبنيل 1280×720 بهوية القناة |
| ٦ | `upload.py` | رفع على يوتيوب بحالة private + الثامبنيل + تسجيل الفيديو في `history.json` |

`pipeline.py` بيشغّل الستة بالترتيب، وأي خطوة تفشل توقّف الباقي وتقول فشلت فين.

## اللي محتاج إيدك (مرة واحدة بس)

1. **المستودع على GitHub** — موجود: [coach-gado-auto](https://github.com/mohamdali1587-abd/coach-gado-auto) (Public).
2. **مفتاح Gemini API** من [aistudio.google.com/apikey](https://aistudio.google.com/apikey) — مجاني.
3. **مفتاح Pixabay** من [pixabay.com/api/docs](https://pixabay.com/api/docs/) — مجاني (لازم تعمل حساب وتطلب المفتاح من صفحة الـ API).
4. **موافقة يوتيوب (OAuth)** مرة واحدة من جهازك:
   - اعمل مشروع في [console.cloud.google.com](https://console.cloud.google.com)
   - فعّل **YouTube Data API v3**
   - OAuth consent screen → External → ضيف إيميلك كـ test user
   - Credentials → Create credentials → OAuth client ID → **Desktop app** → نزّل الـ JSON باسم `client_secret.json`
   - شغّل: `python get_token.py` → يفتح المتصفح، توافق، يطلع `token.json`
5. **أربعة أسرار في المستودع** (Settings → Secrets and variables → Actions):

| السر | إيه هو |
| --- | --- |
| `GEMINI_API_KEY` | مفتاح Gemini |
| `PIXABAY_API_KEY` | مفتاح Pixabay |
| `YOUTUBE_CLIENT_SECRET_B64` | `base64 client_secret.json` |
| `YOUTUBE_TOKEN_B64` | `base64 token.json` |

لتحويل أي ملف لـ base64:

```bash
# macOS / Linux
base64 -w 0 client_secret.json
# Windows PowerShell
[Convert]::ToBase64String([IO.File]::ReadAllBytes("client_secret.json"))
```

`get_token.py` بيطبع الـ base64 بتاع التوكن جاهز، فمش محتاج تحسبه بنفسك.

## التكلفة

صفر. كل الخدمات ليها حد مجاني يكفي فيديو واحد في الأسبوع بمساحة كبيرة:

- **Gemini free tier**: عشرات الطلبات في اليوم — الفيديو بياخد طلب واحد.
- **Pixabay**: ١٠٠ طلب في الدقيقة — الفيديو بياخد ٤–٦ طلبات بس.
- **edge-tts**: مجاني بدون مفتاح.
- **YouTube Data API**: ١٠٠٠٠ وحدة يوميًا، والرفع بيكلف ١٦٠٠ — أسبوعيًا رقم صغير جدًا.
- **GitHub Actions**: مجاني للمستودعات العامة، و٢٠٠٠ دقيقة شهريًا للخاصة. التشغيلة ٥–١٠ دقايق.

## التشغيل عندك محليًا

```bash
pip install -r requirements.txt

# لازم ffmpeg يكون متسطّب (brew install ffmpeg / sudo apt install ffmpeg)

# تجربة كاملة من غير أي مفتاح ولا رفع — بتطلع فيديو حقيقي بترجمة
python pipeline.py --offline

# تشغيل حقيقي بدون رفع
export GEMINI_API_KEY=...
export PIXABAY_API_KEY=...
python pipeline.py --no-upload

# تشغيل حقيقي مع الرفع
python pipeline.py --privacy private
```

كل خطوة كمان بتشتغل لوحدها، مثلًا:

```bash
python generate_script.py --topic "walking for fat loss" --template myths
python tts.py --voice en-US-GuyNeural --rate +5%
python fetch_media.py --orientation portrait
python build_video.py --ratio 9x16 --fill blur
python thumbnail.py --text "3 MISTAKES AT HOME"
python upload.py --dry-run          # بيطبع الطلب اللي هيتبعت بدون رفع
```

## اللغة

الافتراضي إنجليزي. لتغيير لغة السكربت والصوت والترجمة كلها مع بعض:

```bash
python pipeline.py --language ar      # عربي مصري
python pipeline.py --language en      # إنجليزي
```

أو من غير كود: Actions → Weekly video → Run workflow → `language: ar`.
أو ثابت في المستودع: Settings → Variables → `SCRIPT_LANGUAGE = ar`.

- الأصوات: `en` → `en-US-ChristopherNeural`، `ar` → `ar-EG-ShakirNeural` (بدون مفتاح).
- تقدر تحدد صوت معيّن بـ `TTS_VOICE` لو عايز صوت تاني من قايمة edge-tts.
- الترجمة العربية بتتكتب من اليمين للشمال؛ لو الخط في الصورة طلع مربعات سطّب خط فيه حروف عربية.

## فريمات الهوية (مش لازم كل مشهد يبقى ستوك)

المشهد في ملف السكربت يقدر يطلب **فريم هوية** بدل مقطع ستوك:

```json
{
  "narration": "That usually isn't a plateau. It's a measurement problem.",
  "visual": "brand frame",
  "brand": { "kicker": "The real reason", "headline": "IT'S NOT A PLATEAU | IT'S MEASUREMENT" }
}
```

- الفريم بيتولّد بـ `brand_frames.py`: خلفية سودا `#1A1A1B`، شخطة أحمر `#DB2126` ورا الكلام،
  بادج الحرف **G**، واسم `@mohamed_gadoo0` في الآخر، والكلام أبيض عريض بحروف كابيتال.
- `|` في العنوان بتقص السطر في المكان اللي إنت عايزه، والكود بيصغّر الخط لو السطر طويل.
- الفريم بيتحوّل لمقطع بزوم بطيء جدًا (zoompan) عشان ميبقاش صورة واقفة.
- مش محتاج مفتاح Pixabay ولا فحص رؤية للمشهد ده، ومحتوى الفريم من كلامك إنت.
- لو حطيت ملف اللوجو الحقيقي في `assets/logo.png` الكود بيستخدمه مكان بادج الحرف G أوتوماتيك.
- الفريمات بتتحفظ في `output/brand/frame_XX.png` عشان تراجعها قبل الفيديو.

مشهد من غير `brand` بيفضل يمشي على مقاطع Pixabay زي الأول.

## اختيار المقاطع

Pixabay بتدور على **كلمات**، مش على جمل. عشان كده:

- كل مشهد بيطلب كلمات بحث قصيرة من السكربت نفسه (`visual`) — ٢–٤ كلمات.
- الكود بينزّل **tags** المقطع وعنوانه وبيتحقق إنها فعلاً فيها كلمات المشهد.
  أي مقطع مش مدعوم بتاجاته بيترفض، ويجرّب استعلام أبسط.
- بعد التنزيل، **بيتبعت فريم واحد من المقطع لموديل رؤية** (نفس مفتاح Gemini المجاني)
  ويسأله: الفريم ده بيوضح المشهد ده فعلًا؟ ولو الجواب لأ المقطع بيترمى وبيجرّب غيره.
  اللي بيتبعت صور من مكتبة Pixabay بس — مفيش أي حاجة من صورك أو ملفاتك.
- لو مفيش مقطع عدّى الفحص، المشهد بيتشال خالص بدل ما يتحطله مقطع قريب
  (والسكربت والصوت والترجمة بيتظبطوا على المشاهد الباقية)، والتقرير بيقول أي مشهد اتشال وليه.
- لو Gemini نفسه واقع (503) الفحص بيعدّي كمشهد غير متأكد منه = بيتشال، مش بيتحط.
- كل مقطع بيحتفظ بفريم مراجعة في `output/review/` عشان تشوف بعينك من غير ما تتفرج على الفيديو.
- `--no-verify` بيقفل الفحص لو عايز تجربة سريعة.
- أكتر مقاطع Pixabay أفقية، فالفيديو الرأسي بيحط الصورة كاملة في النص
  وبيملا الفراغ بنسخة مموّهة منها (`--fill blur`)، بدل ما يقطع الصورة.
  لو عايز القص القديم: `--fill crop`.

## قائمة السكربتات (الفيديوهات بتتنشر من اللي إنت كاتبه بس)

الفيديو مبيطلعش من الموديل على طول. كل سكربت بيتكتب ويتراجع إيديًا الأول:

- السكربتات الجاهزة عايشة في `scripts/queue/` — ملف JSON لكل فيديو، نفس شكل `coach-gado-001.json`:
  `id`, `title`, `description`, `tags`, `hashtags`, و`scenes` وكل مشهد فيه `narration` و`visual`
  واختياريًا `brand` للفريمات.
- كل تشغيلة بتاخد **أول سكربت في القايمة مش متنشر قبل كده** — المقارنة بـ id والعنوان على `history.json`.
  يعني أي سكربت اتنشر مش هيتكرر أبدًا (الفيديو الخاص اللي على القناة دلوقتي متسجل كده فعلًا).
- **لو القايمة فاضية: التشغيلة بتتخطى ومفيش حاجة بتترفع** — القناة مبتخترعش كلام لوحدها.
- أي سكربت في القايمة بيكسر قواعد المحتوى (مفيش نتايج مضمونة، مفيش نصايح طبية، مفيش أسعار،
  مفيش خصومات أو "عملاء محدودين") **بيوقف التشغيلة بصوت عالي** بدل ما ينزل براند غلط.
- بتعرف تشوف اللي متبقي: لسّة في القايمة كذا سكربت لسّة متنشرش.

## الجدولة

`.github/workflows/weekly.yml` (اسمه "Daily video"):

- **تلقائي**: كل يوم ٠٦:٠٠ UTC = **٠٨:٠٠ صباحًا بتوقيت القاهرة** (في التوقيت الصيفي ٠٩:٠٠).
  التشغيلات المجدولة بتنشر الفيديو **عام (Public)** على طول.
- **يدوي**: Actions → Daily video → Run workflow، وتقدر تحدد الموضوع وحالة الظهور واللغة وتوقف الرفع.
- **إيقاف النشر اليومي**: رسالة واحدة لإنستينكت، أو من جيت هب: Actions → Daily video → ⋯ → Disable workflow.
  الرجوع: Enable workflow من نفس المكان.

بعد كل تشغيلة ناجحة بيحدّث `history.json` ويرفعه للمستودع، عشان الفيديو الجاي ميعيدش نفس السكربت.

## الملفات

```
generate_script.py   اختيار السكربت من القايمة (Gemini يدوي فقط) + فحص الطبية والتسويق ومنع التكرار
tts.py               الصوت والترجمة بـ edge-tts
fetch_media.py       مقاطع Pixabay + فريمات الهوية + manifest وcredits.txt فيهم المصدر والاسم
brand_frames.py      فريمات الهوية (أسود/أحمر/أبيض + بادج G + اسم الحساب)
build_video.py       التركيب بـ MoviePy + حرق الترجمة بـ ffmpeg
thumbnail.py         الثامبنيل بـ Pillow
upload.py            الرفع على يوتيوب (Data API v3)
get_token.py         موافقة يوتيوب مرة واحدة
pipeline.py          تشغيل كل الخطوات بالترتيب
common.py            المسارات، history، فحص الوعود، أدوات مشتركة
history.json         الفيديوهات والمواضيع المستخدمة (بيتحدّث أوتوماتيك)
requirements.txt     الباكدجات
.github/workflows/weekly.yml   الجدولة
assets/              اختياري: font.ttf و watermark.png
tests/               اختبارات سريعة من غير أي مفتاح
```

## قواعد المحتوى

- لغة واحدة في كل فيديو (إنجليزي أو عربي مصري)، صوت هادي وواضح، بدون مبالغات.
- **ممنوع** أي وعد طبي أو نتيجة مضمونة: cure / treat / detox / miracle / guarantee /
  «اخسر ٥ كيلو في أسبوع» / spot reduction. الكود بيفحص كل سكربت
  (`common.MEDICAL_PATTERNS`) ويرفض اللي فيه أي عبارة من دي.
- كل وصف فيه سطر إن ده معلومات عامة ومش نصيحة طبية.
- كل مشهد فيه تنبيه «توقف لو حسّيت بألم».
- مفيش وجوه ولا كلام منسوب لشخص حقيقي، فالقناة faceless بالكامل.
- Pixabay بتطلب إنك تقول المصدر: `media/credits.txt` بيتكتب تلقائيًا وفيه اسم صاحب كل مقطع ورابط صفحته، وينفع تلزقه في الوصف لو حبيت.

## الاختبارات

```bash
python -m unittest discover -s tests -t . -v
```

بتغطي: منع التكرار، فحص الوعود الطبية، بناء الترجمة، توزيع مدة المشاهد،
اختيار ملف Pixabay المناسب، كلمات البحث وفحص تاجات المقاطع، الخلفية المموّهة،
اختيار الصوت حسب اللغة، وتجهيز بيانات الرفع.

## حل المشاكل

| المشكلة | الحل |
| --- | --- |
| `Missing environment variable GEMINI_API_KEY` | ضيف السر في المستودع أو export محليًا |
| `Gemini HTTP 429` | تعدّيت الحد المجاني اليومي — استنى يوم أو غيّر الموديل بـ `--model` |
| `Gemini HTTP 503` | السيرفر مزحوم مؤقتًا (مش مشكلة في الكود) — أعد التشغيل بعد شوية. للتجربة من غير Gemini: Run workflow بـ `script_source: sample` |
| `Pixabay rate limit hit` | أكتر من ١٠٠ طلب في الدقيقة — استنى دقيقة وأعد التشغيل |
| `Gemini HTTP 404` أو موديل مش موجود | جوجل بتغيّر أسماء الموديلات؛ شوف [الصفحة دي](https://ai.google.dev/gemini-api/docs/models) واستخدم `--model` بالاسم الحالي (الافتراضي `gemini-3.8-flash` ومجاني) |
| `Pixabay rejected the key` | المفتاح غلط أو لسه متفعّلش من صفحة الـ API |
| `edge-tts failed after 3 attempts` | مشكلة نت أو حجب مؤقت؛ أعد التشغيل |
| `token.json not found` | شغّل `get_token.py` على جهازك وضيف `YOUTUBE_TOKEN_B64` |
| `invalid_grant` عند الرفع | التوكن انتهى أو الإيميل غيّر الباسورد — شغّل `get_token.py` تاني |
| الترجمة مش ظاهرة | تأكد إن ffmpeg متسطّب بـ libass (`ffmpeg -filters | grep subtitles`) |
| الخطوط مربعات | سطّب `fonts-dejavu-core` (الـ workflow بيسطّبها) |

## اللي المشروع مش بيعمله

- مش بيعمل حساب ولا مستودع ولا مفاتيح بدل عنك.
- مش بينشر Public أوتوماتيك — الافتراضي private ومراجعته عليك.
- مش بيشتري أي حاجة ولا بيستخدم أي خدمة مدفوعة.
- مش بيرد على تعليقات ولا بيعمل تحليل للقناة (ممكن نضيفها بعدين).

</div>
