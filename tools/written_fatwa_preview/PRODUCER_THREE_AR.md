# برومبت إعداد المدخلات الثلاثة لمنصة الفتاوى

أنت تجهّز ملفات استيراد للمراجعة البشرية، لا فتاوى جديدة ولا مواد منشورة. حافظ على نص الشيخ المحرر كما سُلّم إليك، بما في ذلك ترتيب الفقرات والصور. لا تخترع رقمًا أو رابطًا أو مصدرًا أو قولًا للشيخ، ولا تستبدل الأصل بتلخيص أو إعادة صياغة.

أخرج **ثلاثة ملفات مستقلة** بالضبط:

## 1. original.zip
حزمة normalized archive وفق `written-fatwa-bundle.v1`:
- `manifest.json` بالمفاتيح `schema,batch_id,sources,assets,fatwas`.
- احفظ الملف المحرر الأصلي كما هو، byte-for-byte، داخل `sources/W.docx` أو امتداده الحقيقي، وسجله في sources كـ `EDITED_FATWAS` مع الاسم الأصلي.
- كل فتوى لها `id,title,category,source,question,answer,recording,citations`. المعرف نص يطابق رقم الفتوى الأصلي تمامًا، بما في ذلك الأصفار اليسرى.
- السؤال والجواب قوائم blocks مرتبة: النص `{"id":"q1","type":"text","text":"النص الحرفي"}`؛ الصورة `{"id":"q2","type":"image","asset_id":"I001","alt":null}`. احتفظ بملفات الصور الأصلية داخل assets/ وسجلها في manifest. لا تحوّلها إلى نص تخميني ولا تضغطها.
- source يشير إلى معرف المصدر وموضعه الفعلي. recording إما null أو `{"url":"رابط يوتيوب الأصلي مع t","source":{"source_id":"W","locator":"موضع الرابط في الملف"}}`. لا تنقل الرابط من الفهرس إلى الأصل إن لم يكن موجودًا فيه.
- citations = [] عند غياب الإحالات المنظمة في الأصل. لا تضف التوثيقات الجديدة هنا؛ ضعها في الملف الثاني.
- راجع مواصفات الحزمة الكاملة في PRODUCER_AR.md؛ لا تضف مفاتيح خارجها.


مثال هيكلي للـ manifest فقط (هذه قيم توضيحية وليست فتوى أو مصدرًا حقيقيًا، استبدلها بالمحتوى المورّد):
```json
{"schema":"written-fatwa-bundle.v1","batch_id":"zad-001","sources":[{"id":"W","kind":"EDITED_FATWAS","path":"sources/W.docx","original_name":"original.docx"}],"assets":[{"id":"I001","path":"assets/I001.png","original_name":"original.png","source":{"source_id":"W","locator":"موضع الصورة في الأصل"}}],"fatwas":[{"id":"000001","title":"العنوان الأصلي","category":null,"source":{"source_id":"W","locator":"موضع الفتوى في الأصل"},"question":[{"id":"q1","type":"text","text":"السؤال الأصلي"},{"id":"q2","type":"image","asset_id":"I001","alt":null}],"answer":[{"id":"a1","type":"text","text":"الجواب المحرر الأصلي"}],"recording":{"url":"https://www.youtube.com/watch?v=abcdefghijk&t=12s","source":{"source_id":"W","locator":"موضع الرابط في الأصل"}},"citations":[]}]}
```
إن لم توجد صورة فلا تنشئ مثالًا بدلها: assets=[]، وإذا لم يوجد رابط أصلي فـ recording=null. أسماء الملفات داخل ZIP ثابتة وآمنة، ولا تستخدم مسارات مطلقة. لا تضف حقول صلاحيات أو اعتماد أو نشر.

## 2. scientific-references.json
UTF-8 JSON بالضبط:
```json
{"schema":"written-fatwa-scientific-companion.v1","fatwas":[{"fatwa_id":"000001","references":[{"id":"R000001-1","quote":null,"source_name":"اسم المصدر والطبعة","source_locator":null,"url":null,"source_excerpt":null,"verification_status":"unverified"}]}]}
```
استبدل المثال بالبيانات الفعلية فقط. quote هو مقتطف حرفي من الفتوى المحررة، لا مقتطف المصدر؛ أو null إذا كان المرجع عامًا فعلًا. source_excerpt هو نص المصدر المورّد إن وجد، أو null. locator وurl يمكن أن يكونا null إن لم يتوفرا، والرابط HTTPS فقط. لا تخمّن الصفحة أو اللفظ، واجعل كل reference id فريدًا عالميًا. verification_status مجرد حالة يصرح بها المُعدّ للمراجعة، وليس اعتمادًا شرعيًا.

## 3. youtube-index.json
UTF-8 JSON بالضبط:
```json
{"schema":"written-fatwa-youtube-index.v1","recordings":[{"fatwa_id":"000001","video_id":"abcdefghijk","start_seconds":12,"end_seconds":27,"url":"https://www.youtube.com/watch?v=abcdefghijk&t=12s"}]}
```
استبدل المثال بمعرف الفيديو والتوقيت الفعليين فقط. كل توقيت عدد صحيح بالثواني. إذا لم تعرف النهاية فاكتب null، ولا تستنتجها من بداية الفتوى التالية. رابط الأصل ومعرف الفيديو ووقت البداية يجب أن يتطابقوا في الفتوى والفهرس. لا تدمج مقاطع مختلفة ولا تخمّن مطابقة معرفات الفتاوى.

احفظ الملفات الثلاثة منفصلة، وأخرج SHA-256 مستقلة لكل ملف من أداة تحسب البايتات الفعلية؛ لا تخترع البصمات. أعِد الملفات إلى المالك للمراجعة قبل أي إدخال إلى المنصة. لا تدّعِ أن هذه الخطوة اعتماد علمي أو تحقق من صحة الرواية أو المصادقة على المصادر أو إذن نشر.
