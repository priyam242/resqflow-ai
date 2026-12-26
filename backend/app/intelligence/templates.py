"""Concise WhatsApp-style multilingual response templates (en, hi, hinglish, ta)."""

from __future__ import annotations

from ..models.patterns import BrandConfig
from .language import LanguageCode


def _pick(lang: LanguageCode, variants: dict[LanguageCode, str]) -> str:
    return variants.get(lang, variants["en"])


def is_action_allowed(brand_config: BrandConfig | None, action: str) -> bool:
    """Check whether BrandConfig permits the requested recovery action."""
    if brand_config is None or not isinstance(brand_config.allowed_actions_json, list):
        return True
    allowed = {str(a).strip().lower() for a in brand_config.allowed_actions_json}
    if not allowed:
        return True
    return action.lower() in allowed


def initial_outreach(
    *,
    reason_code: str | None,
    brand: str | None,
    cod_amount: float | None,
    lang: LanguageCode,
) -> str:
    """Generate initial NDR outreach message without leaking phone or address PII."""
    brand_label = brand or "your order"
    amount_note = f" (COD INR {int(cod_amount)})" if cod_amount else ""
    reason = (reason_code or "").upper()

    if reason == "ADDRESS_ISSUE":
        return _pick(
            lang,
            {
                "en": f"Hi! Delivery for {brand_label}{amount_note} failed due to an address issue. Choose Update address for the full address, landmark and 6-digit pincode check. Choose STOP to opt out.",
                "hi": f"नमस्ते! पते की वजह से {brand_label}{amount_note} की डिलीवरी नहीं हुई। पूरा पता, लैंडमार्क और 6-अंकों का पिनकोड जाँचने के लिए “पता बदलें” चुनें। संदेश बंद करने के लिए STOP चुनें।",
                "hinglish": f"Namaste! {brand_label}{amount_note} ki delivery address issue ki wajah se nahi ho paayi. Address, landmark aur 6-digit pincode check ke liye “Address badlein” chunein. Opt out ke liye STOP chunein.",
                "ta": f"வணக்கம்! முகவரி சிக்கலால் {brand_label}{amount_note} டெலிவரி செய்ய முடியவில்லை. முகவரி, அடையாளம் மற்றும் 6 இலக்க பின்கோடைச் சரிபார்க்க “முகவரியை மாற்று” என்பதைத் தேர்வு செய்யவும். நிறுத்த STOP என்பதைத் தேர்வு செய்யவும்.",
            },
        )
    if reason == "COD_NOT_READY":
        return _pick(
            lang,
            {
                "en": f"Hi! Delivery for {brand_label}{amount_note} was missed as cash was not ready. Would you like to schedule a re-attempt (morning/afternoon/evening) or switch to online payment? Choose STOP to opt out.",
                "hi": f"नमस्ते! {brand_label}{amount_note} की डिलीवरी नकद तैयार न होने से नहीं हो सकी। क्या आप री-अटेम्प्ट (सुबह/दोपहर/शाम) चाहते हैं या ऑनलाइन भुगतान करना चाहेंगे? STOP चुनकर बंद कर सकते हैं।",
                "hinglish": f"Namaste! {brand_label}{amount_note} ki delivery cash ready na hone se miss hui. Kya aap re-attempt (subah/dopahar/shaam) schedule karenge ya online pay? STOP chunkar opt out kar sakte hain.",
                "ta": f"வணக்கம்! {brand_label}{amount_note} டெலிவரி பணம் தயாராக இல்லாததால் தவறியது. மறுமுயற்சி (காலை/மதியம்/மாலை) வேண்டுமா அல்லது ஆன்லைனில் செலுத்தலாமா? STOP என்பதைத் தேர்வு செய்யலாம்.",
            },
        )
    if reason == "CUSTOMER_REFUSED":
        return _pick(
            lang,
            {
                "en": f"Hi! We noticed delivery for {brand_label}{amount_note} was declined. Would you like to reschedule delivery or confirm return/cancellation? Choose STOP to opt out.",
                "hi": f"नमस्ते! {brand_label}{amount_note} की डिलीवरी अस्वीकार की गई थी। क्या आप दोबारा डिलीवरी चाहते हैं या ऑर्डर वापस (रिटर्न) करना चाहते हैं? STOP चुनकर बंद कर सकते हैं।",
                "hinglish": f"Namaste! {brand_label}{amount_note} ki delivery decline hui thi. Kya aap re-delivery schedule karna chahenge ya return confirm karein? STOP chunkar opt out kar sakte hain.",
                "ta": f"வணக்கம்! {brand_label}{amount_note} டெலிவரி மறுக்கப்பட்டது. மீண்டும் டெலிவரி வேண்டுமா அல்லது ஆர்டரை திருப்பி அனுப்பலாமா? STOP என்பதைத் தேர்வு செய்யலாம்.",
            },
        )

    return _pick(
        lang,
        {
            "en": f"Hi! We missed delivering {brand_label}{amount_note}. When should we re-attempt (next 3 days, morning/afternoon/evening), or choose STOP to opt out?",
            "hi": f"नमस्ते! {brand_label}{amount_note} की डिलीवरी नहीं हो पाई। कृपया बताएं कि हम कब दोबारा प्रयास करें (अगले 3 दिनों में, सुबह/दोपहर/शाम)? STOP चुनकर बंद कर सकते हैं।",
            "hinglish": f"Namaste! {brand_label}{amount_note} ki delivery miss ho gayi. Aap kab re-attempt chahenge (agle 3 din mein, subah/dopahar/shaam)? STOP chunkar opt out kar sakte hain.",
            "ta": f"வணக்கம்! {brand_label}{amount_note} டெலிவரி தவறிவிட்டது. எப்போது மீண்டும் டெலிவரி செய்யலாம் (இன்று முதல் 3 நாட்களுக்குள், காலை/மதியம்/மாலை)? STOP என்பதைத் தேர்வு செய்யலாம்.",
        },
    )


def confirm_reattempt(date_str: str, slot: str, lang: LanguageCode) -> str:
    return _pick(
        lang,
        {
            "en": f"Please confirm: schedule re-attempt on {date_str} ({slot})? Reply 'Yes' to confirm.",
            "hi": f"कृपया पुष्टि करें: क्या हम {date_str} ({slot}) के लिए दोबारा डिलीवरी शेड्यूल करें? 'हाँ' लिखकर कन्फर्म करें।",
            "hinglish": f"Please confirm karein: kya {date_str} ({slot}) ke liye re-attempt schedule kar dein? Confirm karne ke liye 'Haan sahi hai' likhein.",
            "ta": f"தயவுசெய்து உறுதிப்படுத்தவும்: {date_str} ({slot}) அன்று மீண்டும் டெலிவரி செய்யலாமா? உறுதிப்படுத்த 'ஆம், சரி' என பதிலளிக்கவும்.",
        },
    )


def confirm_address(line1: str, landmark: str, city: str, pincode: str, lang: LanguageCode) -> str:
    lm_part = f", near {landmark}" if landmark else ""
    city_part = f", {city}" if city else ""
    return _pick(
        lang,
        {
            "en": f"Please confirm updated address: {line1}{lm_part}{city_part} - {pincode}. Reply 'Yes, correct' to confirm.",
            "hi": f"कृपया नया पता कन्फर्म करें: {line1}{lm_part}{city_part} - {pincode}। पुष्टि के लिए 'हाँ, सही है' लिखें।",
            "hinglish": f"Please apna updated address confirm karein: {line1}{lm_part}{city_part} - {pincode}. Confirm karne ke liye 'Haan sahi hai' likhein.",
            "ta": f"புதிய முகவரியை உறுதிப்படுத்தவும்: {line1}{lm_part}{city_part} - {pincode}. உறுதிப்படுத்த 'ஆம், சரி' என பதிலளிக்கவும்.",
        },
    )


def confirm_prepaid(lang: LanguageCode) -> str:
    return _pick(
        lang,
        {
            "en": "Please confirm: switch this order to prepaid? Once confirmed, our delivery system will send your official payment link.",
            "hi": "कृपया पुष्टि करें: क्या इस ऑर्डर को प्रीपेड (ऑनलाइन भुगतान) में बदल दें? पुष्टि के बाद सिस्टम आपको आधिकारिक पेमेंट लिंक भेजेगा।",
            "hinglish": "Please confirm karein: kya order ko prepaid (online payment) mein switch kar dein? Confirm karne ke baad system aapko official payment link bhej dega.",
            "ta": "தயவுசெய்து உறுதிப்படுத்தவும்: ஆர்டரை ஆன்லைன் (Prepaid) முறைக்கு மாற்றலாமா? உறுதிப்படுத்தியதும் அதிகாரப்பூர்வ பணம் செலுத்தும் இணைப்பு அனுப்பப்படும்.",
        },
    )


def confirm_rto(lang: LanguageCode) -> str:
    return _pick(
        lang,
        {
            "en": "Please confirm: do you want to cancel this shipment and return it to the seller (RTO)? Reply 'Yes' to confirm.",
            "hi": "कृपया पुष्टि करें: क्या आप यह ऑर्डर रद्द करके वापस भेजना (RTO) चाहते हैं? पुष्टि के लिए 'हाँ' लिखें।",
            "hinglish": "Please confirm karein: kya aap yeh order cancel karke return (RTO) karwana chahte hain? Confirm karne ke liye 'Haan sahi hai' likhein.",
            "ta": f"தயவுசெய்து உறுதிப்படுத்தவும்: இந்த ஆர்டரை ரத்து செய்து திருப்பி அனுப்பலாமா (RTO)? உறுதிப்படுத்த 'ஆம், சரி' என பதிலளிக்கவும்.",
        },
    )


def ask_valid_pincode(bad_pincode: str, lang: LanguageCode, *, not_serviceable: bool = False) -> str:
    if not_serviceable:
        return _pick(
            lang,
            {
                "en": f"Sorry, pincode {bad_pincode} is not serviceable. Please share a serviceable 6-digit pincode for your address.",
                "hi": f"माफ़ कीजिए, पिनकोड {bad_pincode} पर सेवा उपलब्ध नहीं है। कृपया अपने पते का सही 6-अंकों वाला पिनकोड भेजें।",
                "hinglish": f"Sorry, pincode {bad_pincode} serviceable nahi hai. Please apne address ke liye valid 6-digit pincode bhejein.",
                "ta": f"மன்னிக்கவும், பின்கோடு {bad_pincode} சேவைக்கு உட்பட்டதல்ல. தயவுசெய்து சரியான 6 இலக்க பின்கோடை அனுப்பவும்.",
            },
        )
    return _pick(
        lang,
        {
            "en": f"Pincode '{bad_pincode}' looks invalid (must be 6 digits). Please reply with the correct 6-digit pincode.",
            "hi": f"पिनकोड '{bad_pincode}' गलत है (6 अंकों का होना चाहिए)। कृपया सही 6-अंकों का पिनकोड लिखें।",
            "hinglish": f"Pincode '{bad_pincode}' galat hai (6 digits hona chahiye). Please sahi 6-digit pincode bhejein.",
            "ta": f"பின்கோடு '{bad_pincode}' தவறானது (6 இலக்கங்கள் இருக்க வேண்டும்). சரியான 6 இலக்க பின்கோடை அனுப்பவும்.",
        },
    )


def sunday_or_range_rejection(suggested_date_str: str, slot: str, lang: LanguageCode) -> str:
    return _pick(
        lang,
        {
            "en": f"Deliveries are unavailable on Sundays and must be within 3 days. Shall we schedule for {suggested_date_str} ({slot}) instead? Reply 'Yes' to confirm.",
            "hi": f"रविवार को डिलीवरी उपलब्ध नहीं है और तारीख आज से 3 दिन के भीतर होनी चाहिए। क्या हम {suggested_date_str} ({slot}) को शेड्यूल करें? 'हाँ' लिखकर कन्फर्म करें।",
            "hinglish": f"Sunday ko delivery band rehti hai aur date aaj se 3 din ke andar honi chahiye. Kya {suggested_date_str} ({slot}) par schedule kar dein? Confirm karne ke liye 'Haan sahi hai' likhein.",
            "ta": f"ஞாயிற்றுக்கிழமை டெலிவரி இல்லை மற்றும் 3 நாட்களுக்குள் இருக்க வேண்டும். {suggested_date_str} ({slot}) அன்று அமைக்கலாமா? உறுதிப்படுத்த 'ஆம், சரி' என பதிலளிக்கவும்.",
        },
    )


def ask_slot_or_date(lang: LanguageCode) -> str:
    return _pick(
        lang,
        {
            "en": "Which day (today to +3 days, Mon–Sat) and slot (morning, afternoon, or evening) works best for you?",
            "hi": "कृपया बताएं किस दिन (आज से 3 दिन के भीतर, सोम–शनि) और किस समय (सुबह, दोपहर, या शाम) डिलीवरी करें?",
            "hinglish": "Aapko kis din (aaj se 3 din ke andar, Mon-Sat) aur kis slot (subah, dopahar, ya shaam) mein delivery chahiye?",
            "ta": "எந்த நாள் (இன்று முதல் 3 நாட்களுக்குள், திங்கள்–சனி) மற்றும் எந்த நேரம் (காலை, மதியம், மாலை) வசதியாக இருக்கும்?",
        },
    )


def ask_slot_for_date(
    date_str: str,
    lang: LanguageCode,
    *,
    exact_time: str | None = None,
    ambiguous_hour: bool = False,
) -> str:
    if ambiguous_hour and exact_time:
        return _pick(
            lang,
            {
                "en": f"For {date_str}, did you mean {exact_time} in the morning or evening?",
                "hi": f"{date_str} को {exact_time} से आपका मतलब सुबह है या शाम?",
                "hinglish": f"{date_str} ko {exact_time} ka matlab subah (morning) hai ya shaam (evening)?",
                "ta": f"{date_str} அன்று {exact_time} என்பது காலையா அல்லது மாலையா?",
            },
        )
    return _pick(
        lang,
        {
            "en": f"Which slot works best on {date_str}: morning, afternoon, or evening?",
            "hi": f"{date_str} को आपको कौन सा समय (सुबह, दोपहर, या शाम) सुविधाजनक रहेगा?",
            "hinglish": f"{date_str} ke liye kaunsa slot theek rahega — subah (morning), dopahar (afternoon), ya shaam (evening)?",
            "ta": f"{date_str} அன்று காலை, மதியம், அல்லது மாலை — எது வசதியாக இருக்கும்?",
        },
    )


def ask_date_for_slot(slot: str, lang: LanguageCode) -> str:
    return _pick(
        lang,
        {
            "en": f"Got it ({slot} slot). Which day works best (today to +3 days, Mon–Sat)?",
            "hi": f"ठीक है ({slot} स्लॉट)। कृपया बताएं किस दिन (आज से 3 दिन के भीतर, सोम–शनि) डिलीवरी करें?",
            "hinglish": f"Samajh gaya ({slot} slot). Kis din delivery chahiye (aaj se 3 din ke andar, Mon-Sat)?",
            "ta": f"புரிந்தது ({slot} நேரம்). எந்த நாள் (இன்று முதல் 3 நாட்களுக்குள், திங்கள்–சனி) வசதியாக இருக்கும்?",
        },
    )


def confirm_reattempt_with_time_disclaimer(
    date_str: str,
    slot: str,
    time_label: str,
    lang: LanguageCode,
) -> str:
    return _pick(
        lang,
        {
            "en": f"You requested delivery around {time_label}. We cannot guarantee an exact minute/hour, but we can schedule the {slot} slot on {date_str}. Reply 'Yes' to confirm.",
            "hi": f"आपने {time_label} के आसपास डिलीवरी चाही है। हम सटीक समय की गारंटी नहीं दे सकते, लेकिन {date_str} ({slot} स्लॉट) शेड्यूल कर सकते हैं। क्या हम कन्फर्म कर दें? 'हाँ' लिखें।",
            "hinglish": f"Aap {date_str} {slot} ({time_label}) delivery chahte hain. Exact time guarantee nahi kar sakte, lekin {slot} slot schedule kar sakte hain. Kya {date_str} ({slot}) confirm kar dein? Reply 'Haan sahi hai'.",
            "ta": f"{time_label} மணியளவில் டெலிவரி கேட்டுள்ளீர்கள். சரியான நிமிடத்திற்கு உத்தரவாதம் தர முடியாது, ஆனால் {date_str} ({slot}) ஸ்லாட்டை அமைக்கலாம். உறுதிப்படுத்த 'ஆம், சரி' என பதிலளிக்கவும்.",
        },
    )


def elapsed_slot_today(
    date_str: str,
    slot: str,
    lang: LanguageCode,
    *,
    exact_time: str | None = None,
) -> str:
    label = f"{exact_time} ({slot})" if exact_time else slot
    if slot == "evening":
        return _pick(
            lang,
            {
                "en": f"Today's {label} window ({date_str}) has already passed. Which slot tomorrow works best (morning, afternoon, or evening)?",
                "hi": f"आज का {label} समय ({date_str}) बीत चुका है। क्या हम कल सुबह, दोपहर या शाम का कोई स्लॉट चुनें?",
                "hinglish": f"Aaj ka {label} time ({date_str}) already nikal chuka hai. Kal subah, dopahar, ya shaam mein se kaunsa slot theek rahega?",
                "ta": f"இன்றைய {label} நேரம் ({date_str}) கடந்துவிட்டது. நாளை காலை, மதியம் அல்லது மாலை எந்த நேரம் வசதியாக இருக்கும்?",
            },
        )
    return _pick(
        lang,
        {
            "en": f"Today's {label} window ({date_str}) has already passed. Would you like an evening slot today or delivery tomorrow?",
            "hi": f"आज का {label} समय ({date_str}) बीत चुका है। क्या आप आज शाम या कल का कोई स्लॉट चुनना चाहेंगे?",
            "hinglish": f"Aaj ka {label} slot ({date_str}) already nikal chuka hai. Kya aap aaj evening ya kal koi aur slot chahenge?",
            "ta": f"இன்றைய {label} நேரம் ({date_str}) கடந்துவிட்டது. இன்று மாலை அல்லது நாளை வேறு நேரம் வேண்டுமா?",
        },
    )


def invalid_calendar_date(lang: LanguageCode) -> str:
    return _pick(
        lang,
        {
            "en": "That calendar date does not look valid. Please pick an eligible day between today and +3 days (Mon–Sat).",
            "hi": "यह कैलेंडर तारीख मान्य नहीं है। कृपया आज से 3 दिन के भीतर (सोम–शनि) कोई सही तारीख बताएं।",
            "hinglish": "Yeh calendar date sahi nahi lag rahi. Please aaj se 3 din ke andar (Mon-Sat) koi valid din batayein.",
            "ta": "இந்தத் தேதி சரியானதாகத் தெரியவில்லை. இன்று முதல் 3 நாட்களுக்குள் (திங்கள்–சனி) சரியான நாளைத் தெரிவிக்கவும்.",
        },
    )


def unsupported_delivery_time(time_label: str | None, date_str: str | None, lang: LanguageCode) -> str:
    t_txt = f" ({time_label})" if time_label else ""
    if date_str:
        return _pick(
            lang,
            {
                "en": f"Midnight/late-night delivery{t_txt} is unavailable for COD shipments. Which daytime slot works on {date_str}: morning, afternoon, or evening?",
                "hi": f"आधी रात / देर रात{t_txt} की डिलीवरी उपलब्ध नहीं है। {date_str} को सुबह, दोपहर या शाम में से कौन सा समय ठीक रहेगा?",
                "hinglish": f"Midnight / late-night delivery{t_txt} available nahi hai. {date_str} ke liye morning, afternoon, ya evening slot mein se kaunsa sahi rahega?",
                "ta": f"நள்ளிரவு / இரவு நேர டெலிவரி{t_txt} கிடைக்காது. {date_str} அன்று காலை, மதியம் அல்லது மாலை ஆகியவற்றில் எது வசதியாக இருக்கும்?",
            },
        )
    return _pick(
        lang,
        {
            "en": f"Midnight/late-night delivery{t_txt} is unavailable for COD shipments. Please choose a valid day (Mon–Sat) and morning, afternoon, or evening slot.",
            "hi": f"आधी रात / देर रात{t_txt} की डिलीवरी उपलब्ध नहीं है। कृपया सही दिन (सोम–शनि) और सुबह, दोपहर या शाम का स्लॉट बताएं।",
            "hinglish": f"Midnight / late-night delivery{t_txt} available nahi hai. Please valid din (Mon-Sat) aur morning, afternoon, ya evening slot batayein.",
            "ta": f"நள்ளிரவு / இரவு நேர டெலிவரி{t_txt} கிடைக்காது. தயவுசெய்து தகுதியான நாள் (திங்கள்–சனி) மற்றும் காலை, மதியம் அல்லது மாலை நேரத்தைத் தெரிவிக்கவும்.",
        },
    )


def clarify_options_step2(lang: LanguageCode) -> str:
    return _pick(
        lang,
        {
            "en": "I still didn't catch a valid option. Reply with one of these: 1) Tomorrow morning  2) Tomorrow evening  3) Online payment link  4) Human agent.",
            "hi": "कृपया स्पष्ट विकल्प चुनें: 1) कल सुबह  2) कल शाम  3) ऑनलाइन पेमेंट लिंक  4) एजेंट से बात करें।",
            "hinglish": "Please ek option choose karein: 1) Kal subah  2) Kal shaam  3) Online payment link  4) Human agent se baat.",
            "ta": "தயவுசெய்து ஒரு விருப்பத்தைத் தேர்வு செய்யவும்: 1) நாளை காலை  2) நாளை மாலை  3) ஆன்லைன் கட்டணம்  4) மனித உதவி.",
        },
    )


def action_completed(action: str, detail: str, lang: LanguageCode) -> str:
    return _pick(
        lang,
        {
            "en": f"Confirmed! Your {action} request is updated ({detail}). Thank you!",
            "hi": f"पुष्टि हो गई! आपका {action} अनुरोध अपडेट कर दिया गया है ({detail})। धन्यवाद!",
            "hinglish": f"Done! Aapka {action} update confirm ho gaya hai ({detail}). Dhanyavaad!",
            "ta": f"உறுதிப்படுத்தப்பட்டது! உங்கள் {action} கோரிக்கை புதுப்பிக்கப்பட்டது ({detail}). நன்றி!",
        },
    )


def opt_out_confirmation(lang: LanguageCode) -> str:
    return _pick(
        lang,
        {
            "en": "You have been opted out. We will not send any further messages for this shipment.",
            "hi": "आपको ऑप्ट-आउट कर दिया गया है। इस शिपमेंट के लिए अब कोई संदेश नहीं भेजा जाएगा।",
            "hinglish": "Aapko opt out kar diya gaya hai. Is shipment ke liye ab koi message nahi bheja jayega.",
            "ta": "உங்கள் விருப்பப்படி இனி இந்த ஆர்டருக்கான செய்திகள் அனுப்பப்படாது.",
        },
    )


def abuse_polite_close(lang: LanguageCode) -> str:
    return _pick(
        lang,
        {
            "en": "We understand your frustration and apologize for the inconvenience. I am escalating this to our human operations desk so they can assist you.",
            "hi": "असुविधा के लिए हमें खेद है। मैं यह मामला हमारी मानव सहायता टीम (Operations Desk) को सौंप रहा हूँ।",
            "hinglish": "Inconvenience ke liye maafi chahte hain. Main yeh case humari human operations team ko escalate kar raha hoon.",
            "ta": "சிரமத்திற்கு வருந்துகிறோம். எங்கள் மனித உதவி குழுவிற்கு (Operations Desk) இதை அனுப்புகிறேன்.",
        },
    )


def no_promise_guardrail(lang: LanguageCode) -> str:
    return _pick(
        lang,
        {
            "en": "Delivery support cannot offer discounts, refunds, or free shipping. Would you like to schedule a delivery re-attempt, switch to online payment, or return the order?",
            "hi": "डिलीवरी सहायता टीम छूट, रिफंड या मुफ्त डिलीवरी नहीं दे सकती। क्या आप दोबारा डिलीवरी शेड्यूल करना, ऑनलाइन भुगतान करना, या ऑर्डर वापस करना चाहेंगे?",
            "hinglish": "Delivery support discount, refund ya free delivery offer nahi kar sakta. Kya aap re-attempt schedule karna chahenge, online pay karenge, ya order return karein?",
            "ta": "டெலிவரி உதவி குழுவால் தள்ளுபடி, பணம் திரும்பப் பெறுதல் அல்லது இலவச டெலிவரி வழங்க முடியாது. மறு டெலிவரி, ஆன்லைன் கட்டணம் அல்லது ஆர்டர் திரும்ப அனுப்புவதில் எதைத் தேர்வு செய்கிறீர்கள்?",
        },
    )


def off_topic_redirect(lang: LanguageCode) -> str:
    return _pick(
        lang,
        {
            "en": "I can only help with your pending shipment delivery. Would you like to schedule a re-attempt, update your address, pay online, or cancel the order?",
            "hi": "मैं केवल आपकी लंबित डिलीवरी में सहायता कर सकता हूँ। क्या आप री-अटेम्प्ट, पता अपडेट, ऑनलाइन भुगतान, या ऑर्डर रद्द करना चाहते हैं?",
            "hinglish": "Main sirf aapki pending delivery resolve karne mein help kar sakta hoon. Kya aap re-attempt, address update, online pay, ya cancel karna chahenge?",
            "ta": "உங்கள் நிலுவையிலுள்ள டெலிவரிக்கு மட்டுமே என்னால் உதவ முடியும். மறு டெலிவரி, முகவரி மாற்றம், ஆன்லைன் கட்டணம் அல்லது ரத்து செய்ய விரும்புகிறீர்களா?",
        },
    )


def clarify_delivery(lang: LanguageCode) -> str:
    return _pick(
        lang,
        {
            "en": "Please let me know if you want to reschedule delivery (day and morning/afternoon/evening), update your address with 6-digit pincode, pay online, or cancel the order.",
            "hi": "कृपया बताएं कि क्या आप डिलीवरी री-शेड्यूल (दिन और सुबह/दोपहर/शाम), पता अपडेट, ऑनलाइन भुगतान, या ऑर्डर रद्द करना चाहते हैं।",
            "hinglish": "Please batayein kya aap delivery reschedule (din aur subah/dopahar/shaam), address update, online pay, ya order cancel karna chahte hain?",
            "ta": "டெலிவரி மறு அட்டவணை (நாள் மற்றும் காலை/மதியம்/மாலை), முகவரி மாற்றம், ஆன்லைன் கட்டணம் அல்லது ஆர்டர் ரத்து ஆகியவற்றில் எதைச் செய்ய வேண்டும் எனத் தெரிவிக்கவும்.",
        },
    )


def clarify_pending_confirmation(
    action: str | None,
    payload: dict | None,
    lang: LanguageCode,
) -> str:
    """Repeat pending proposal cleanly instead of discarding context on unclear replies."""
    data = payload or {}
    if action == "reattempt" and data.get("date") and data.get("slot"):
        d_str = str(data["date"])
        slot_str = str(data["slot"])
        return _pick(
            lang,
            {
                "en": f"Would you like to confirm delivery re-attempt on {d_str} ({slot_str})? Reply 'Yes' to confirm or tell me your preferred day/slot.",
                "hi": f"क्या आप {d_str} ({slot_str}) की डिलीवरी की पुष्टि करना चाहते हैं? कन्फर्म करने के लिए 'हाँ' लिखें या नया दिन/समय बताएं।",
                "hinglish": f"Kya aap {d_str} ({slot_str}) ki delivery confirm karna chahte hain? Confirm karne ke liye 'Haan' likhein ya apna pasandida din/slot batayein.",
                "ta": f"{d_str} ({slot_str}) அன்று டெலிவரியை உறுதிப்படுத்த விரும்புகிறீர்களா? உறுதிப்படுத்த 'ஆம்' என பதிலளிக்கவும் அல்லது புதிய நாள்/நேரத்தைத் தெரிவிக்கவும்.",
            },
        )
    if action == "address_update" and data.get("pincode"):
        pin_str = str(data["pincode"])
        return _pick(
            lang,
            {
                "en": f"Would you like to confirm updating your delivery address (pincode {pin_str})? Reply 'Yes' to confirm or share the updated address.",
                "hi": f"क्या आप नए पते (पिनकोड {pin_str}) की पुष्टि करना चाहते हैं? 'हाँ' लिखकर कन्फर्म करें या सही पता भेजें।",
                "hinglish": f"Kya aap updated address (pincode {pin_str}) confirm karna chahte hain? 'Haan' likhein ya sahi address bhejein.",
                "ta": f"புதிய முகவரியை (பின்கோடு {pin_str}) உறுதிப்படுத்த விரும்புகிறீர்களா? 'ஆம்' என பதிலளிக்கவும் அல்லது சரியான முகவரியை அனுப்பவும்.",
            },
        )
    if action == "prepaid":
        return confirm_prepaid(lang)
    if action == "rto":
        return confirm_rto(lang)
    return clarify_delivery(lang)


def ask_new_schedule_after_rejection(lang: LanguageCode) -> str:
    """Prompt customer for an alternate day/slot after rejecting proposed schedule."""
    return _pick(
        lang,
        {
            "en": "No problem, I have not scheduled that. Which day (today to +3 days, Mon-Sat) and slot (morning/afternoon/evening) works better for you?",
            "hi": "कोई बात नहीं, मैंने अभी शेड्यूल नहीं किया है। कृपया बताएं किस दिन (आज से 3 दिन के भीतर, सोम-शनि) और किस समय (सुबह/दोपहर/शाम) डिलीवरी करें?",
            "hinglish": "Koi baat nahi, abhi schedule nahi kiya hai. Aap kis din (aaj se 3 din ke andar, Mon-Sat) aur kis slot (subah/dopahar/shaam) mein chahte hain?",
            "ta": "பரவாயில்லை, இன்னும் அட்டவணை செய்யவில்லை. எந்த நாள் (இன்று முதல் 3 நாட்களுக்குள், திங்கள்-சனி) மற்றும் நேரம் (காலை/மதியம்/மாலை) வசதியாக இருக்கும்?",
        },
    )


def human_handoff_requested(lang: LanguageCode) -> str:
    """Acknowledge explicit request to transfer conversation to human operations."""
    return _pick(
        lang,
        {
            "en": "I have transferred your conversation to our human operations desk. An agent will assist you shortly.",
            "hi": "मैंने आपकी बातचीत हमारी मानव सहायता टीम (Operations Desk) को सौंप दी है। एक एजेंट शीघ्र आपकी सहायता करेगा।",
            "hinglish": "Maine aapki chat humari human operations team ko transfer kar di hai. Agent jaldi aapko assist karega.",
            "ta": "உங்கள் உரையாடலை எங்கள் மனித உதவி குழுவிற்கு மாற்றியுள்ளேன். விரைவில் ஒருவர் உதவுவார்.",
        },
    )


def already_confirmed_reply(outcome: str | None, lang: LanguageCode) -> str:
    """Truthfully confirm already-completed action when duplicate confirmation arrives."""
    label = outcome or "delivery"
    return _pick(
        lang,
        {
            "en": f"Your {label} update is already confirmed and recorded. No duplicate action was created.",
            "hi": f"आपका {label} अपडेट पहले ही कन्फर्म और दर्ज हो चुका है। कोई दोहराव नहीं किया गया है।",
            "hinglish": f"Aapka {label} update pehle hi confirm aur record ho chuka hai. Koi duplicate action nahi bana.",
            "ta": f"உங்கள் {label} கோரிக்கை ஏற்கனவே உறுதிப்படுத்தப்பட்டு பதிவு செய்யப்பட்டுள்ளது. மீண்டும் நகல் பதிவு செய்யப்படவில்லை.",
        },
    )


def confirmation_in_progress(lang: LanguageCode) -> str:
    """Inform concurrent caller that a confirmation write-back is already in progress without claiming early success."""
    return _pick(
        lang,
        {
            "en": "Your delivery confirmation is currently being processed. Please wait a moment while we finalize with the delivery system.",
            "hi": "आपकी पुष्टि पर अभी काम चल रहा है। कृपया डिलीवरी सिस्टम से अंतिम पुष्टि होने तक प्रतीक्षा करें।",
            "hinglish": "Aapki confirmation abhi process ho rahi hai. Please delivery system se final confirmation aane tak wait karein.",
            "ta": "உங்கள் உறுதிப்படுத்தல் இப்போது செயலாக்கப்படுகிறது. டெலிவரி அமைப்பிலிருந்து இறுதி உறுதி வரும் வரை சற்று காத்திருக்கவும்.",
        },
    )


def single_reminder(lang: LanguageCode) -> str:
    return _pick(
        lang,
        {
            "en": "Gentle reminder: choose a delivery slot or address help. Choose STOP to opt out.",
            "hi": "अनुस्मारक: डिलीवरी का समय या पते के लिए मदद चुनें। संदेश बंद करने के लिए STOP चुनें।",
            "hinglish": "Gentle reminder: delivery slot ya address help chunein. Messages band karne ke liye STOP chunein.",
            "ta": "நினைவூட்டல்: விநியோக நேரம் அல்லது முகவரி உதவியைத் தேர்வு செய்யவும். செய்திகளை நிறுத்த STOP என்பதைத் தேர்வு செய்யவும்.",
        },
    )


def tms_temporary_handoff(lang: LanguageCode, *, uncertain_outcome: bool = False) -> str:
    if uncertain_outcome:
        return _pick(
            lang,
            {
                "en": "We submitted your request, but could not verify yet whether the delivery system confirmed it. Our human operations team has been notified to check and confirm with you shortly.",
                "hi": "हमने आपका अनुरोध भेजा है, लेकिन अभी यह सत्यापित नहीं हो सका कि डिलीवरी सिस्टम ने इसे कन्फर्म किया या नहीं। हमारी मानव संचालन टीम को सूचित कर दिया गया है और वे शीघ्र आपसे पुष्टि करेंगे।",
                "hinglish": "Humne aapki request bhej di hai, lekin abhi verify nahi ho paaya ki delivery system ne ise confirm kiya ya nahi. Humari operations team ko notify kar diya gaya hai, woh jaldi check karke confirm karegi.",
                "ta": "உங்கள் கோரிக்கையை அனுப்பியுள்ளோம், ஆனால் டெலிவரி அமைப்பு அதை உறுதிப்படுத்தியதா என்பதை இப்போது சரிபார்க்க முடியவில்லை. எங்கள் செயல்பாட்டுக் குழுவிற்குத் தெரிவிக்கப்பட்டுள்ளது; அவர்கள் விரைவில் சரிபார்த்து உறுதிப்படுத்துவார்கள்.",
            },
        )
    return _pick(
        lang,
        {
            "en": "We could not complete this delivery update due to a system issue. I have escalated your request to our human operations team, who will assist you shortly.",
            "hi": "सिस्टम में समस्या के कारण हम यह डिलीवरी अपडेट पूरा नहीं कर सके। मैंने आपका अनुरोध हमारी मानव संचालन टीम को भेज दिया है, जो शीघ्र आपकी सहायता करेगी।",
            "hinglish": "System issue ki wajah se hum yeh delivery update complete nahi kar paaye. Maine aapki request humari operations team ko escalate kar di hai, woh jaldi help karegi.",
            "ta": "கணினி சிக்கல் காரணமாக இந்த டெலிவரி புதுப்பிப்பை முடிக்க முடியவில்லை. உங்கள் கோரிக்கையை எங்கள் செயல்பாட்டுக் குழுவிற்கு அனுப்பியுள்ளேன்; அவர்கள் விரைவில் உதவுவார்கள்.",
        },
    )


def action_restricted_by_policy(
    lang: LanguageCode,
    *,
    allow_reattempt: bool = True,
    allow_address_update: bool = True,
    allow_prepaid: bool = True,
    allow_rto: bool = True,
    guided: bool = False,
) -> str:
    """Return localized guidance listing only the brand-permitted recovery options."""
    en_opts: list[str] = []
    hi_opts: list[str] = []
    hg_opts: list[str] = []
    ta_opts: list[str] = []
    if allow_reattempt:
        en_opts.append("schedule a reattempt")
        hi_opts.append("री-अटेम्प्ट शेड्यूल")
        hg_opts.append("reattempt schedule")
        ta_opts.append("மறுமுயற்சி நேரம்")
    if allow_address_update:
        en_opts.append("update your delivery address")
        hi_opts.append("पता अपडेट")
        hg_opts.append("address update")
        ta_opts.append("முகவரி மாற்றம்")
    if allow_prepaid:
        en_opts.append("switch to online payment")
        hi_opts.append("ऑनलाइन भुगतान")
        hg_opts.append("online payment")
        ta_opts.append("ஆன்லைன் கட்டணம்")
    if allow_rto:
        en_opts.append("confirm return/cancellation")
        hi_opts.append("रिटर्न की पुष्टि")
        hg_opts.append("return confirm")
        ta_opts.append("திரும்ப அனுப்புதல்")

    if not en_opts:
        return human_handoff_requested(lang)

    if guided:
        return _pick(
            lang,
            {
                "en": f"That option is unavailable for this brand's delivery policy. Choose another available option ({', '.join(en_opts)}) or Talk to an agent below.",
                "hi": f"इस ब्रांड की नीति के अनुसार यह विकल्प उपलब्ध नहीं है। नीचे कोई अन्य विकल्प ({', '.join(hi_opts)}) या एजेंट से बात करें चुनें।",
                "hinglish": f"Is brand policy ke according yeh option available nahi hai. Neeche doosra option ({', '.join(hg_opts)}) ya Agent se baat karein chunein.",
                "ta": f"இந்த பிராண்ட் கொள்கையின்படி இந்த விருப்பம் இல்லை. கீழே உள்ள மற்ற விருப்பத்தை ({', '.join(ta_opts)}) அல்லது முகவரிடம் பேசு என்பதைத் தேர்வு செய்யவும்.",
            },
        )

    return _pick(
        lang,
        {
            "en": f"That option is unavailable for this brand's delivery policy. You can still: {', '.join(en_opts)}, or reply 'agent' for human help.",
            "hi": f"इस ब्रांड की नीति के अनुसार यह विकल्प उपलब्ध नहीं है। आप {', '.join(hi_opts)} कर सकते हैं, या सहायता के लिए 'agent' लिखें।",
            "hinglish": f"Is brand policy ke according yeh option available nahi hai. Aap {', '.join(hg_opts)} kar sakte hain, ya help ke liye 'agent' likhein.",
            "ta": f"இந்த பிராண்ட் கொள்கையின்படி இந்த விருப்பம் இல்லை. நீங்கள் {', '.join(ta_opts)} செய்யலாம் அல்லது உதவிக்கு 'agent' என பதிலளிக்கவும்.",
        },
    )


def clarify_targeted(clarify_type: str, lang: LanguageCode) -> str:
    """Return a concise targeted clarification for partial, hesitant, or contextual queries."""
    if clarify_type == "cancel_or_schedule":
        return _pick(
            lang,
            {
                "en": "Do you mean cancelling your order or changing your delivery schedule?",
                "hi": "क्या आप अपना ऑर्डर रद्द करना चाहते हैं या डिलीवरी का समय बदलना चाहते हैं?",
                "hinglish": "Kya aap apna order cancel karna chahte hain ya delivery schedule change karna hai?",
                "ta": "உங்கள் ஆர்டரை ரத்து செய்ய வேண்டுமா அல்லது டெலிவரி நேரத்தை மாற்ற வேண்டுமா?",
            },
        )
    if clarify_type == "payment_options":
        return _pick(
            lang,
            {
                "en": "No problem — if cash isn't ready now, you can switch to an online prepaid payment link or reschedule delivery for another day (morning, afternoon, or evening). Which would you prefer?",
                "hi": "कोई बात नहीं — यदि अभी कैश तैयार नहीं है, तो आप ऑनलाइन पेमेंट लिंक चुन सकते हैं या किसी अन्य दिन (सुबह/दोपहर/शाम) के लिए डिलीवरी री-शेड्यूल कर सकते हैं। आप क्या चाहेंगे?",
                "hinglish": "Koi baat nahi — agar cash abhi ready nahi hai, toh aap online payment link le sakte hain ya kisi aur din (subah/dopahar/shaam) reschedule kar sakte hain. Kya prefer karenge?",
                "ta": "பரவாயில்லை — இப்போது பணம் தயாராக இல்லையென்றால், ஆன்லைன் கட்டண இணைப்பைப் பெறலாம் அல்லது வேறு நாளுக்கு (காலை/மதியம்/மாலை) மறு அட்டவணை செய்யலாம். எது சிறந்தது?",
            },
        )
    if clarify_type == "schedule_deferral":
        return _pick(
            lang,
            {
                "en": "Sure — what day (today up to +3 days, excluding Sundays) and slot (morning, afternoon, or evening) would you prefer for delivery?",
                "hi": "ज़रूर — आप डिलीवरी किस दिन (आज से 3 दिन के भीतर, रविवार छोड़कर) और किस समय (सुबह, दोपहर या शाम) चाहते हैं?",
                "hinglish": "Bilkul — delivery kis din (aaj se +3 din tak, Sunday chhodkar) aur kis slot (subah, dopahar ya shaam) mein karwayein?",
                "ta": "சரி — டெலிவரிக்கு எந்த நாள் (+3 நாட்களுக்குள், ஞாயிறு தவிர) மற்றும் நேரம் (காலை, மதியம், மாலை) வேண்டும்?",
            },
        )
    if clarify_type == "out_of_home_schedule":
        return _pick(
            lang,
            {
                "en": "Got it — when will you be available for delivery? Share a preferred day (tomorrow up to +3 days) and slot (morning, afternoon, or evening).",
                "hi": "समझ गया — आप डिलीवरी के लिए कब उपलब्ध होंगे? कृपया अपनी पसंद का दिन (कल से 3 दिन तक) और समय (सुबह/दोपहर/शाम) बताएं।",
                "hinglish": "Samajh gaya — aap delivery ke liye kab available honge? Please preferred din (kal se +3 din) aur slot (subah/dopahar/shaam) batayein.",
                "ta": "புரிந்தது — நீங்கள் எப்போது டெலிவரிக்கு கிடைப்பீர்கள்? உங்கள் விருப்பமான நாள் (நாளை முதல் +3 நாட்கள்) மற்றும் நேரம் (காலை/மதியம்/மாலை) தெரிவிக்கவும்.",
            },
        )
    if clarify_type == "help_overview":
        return _pick(
            lang,
            {
                "en": "I can help resolve this failed delivery: tell me a day and slot (morning/afternoon/evening) to reschedule, share a full address with 6-digit pincode, ask for an online payment link, or request order cancellation/human agent help.",
                "hi": "मैं इस डिलीवरी में मदद कर सकता हूँ: री-शेड्यूल के लिए दिन व समय (सुबह/दोपहर/शाम) बताएं, 6-अंकों के पिनकोड के साथ नया पता दें, ऑनलाइन पेमेंट लिंक मांगें, या ऑर्डर रद्द / एजेंट से बात करें।",
                "hinglish": "Main is delivery mein madad kar sakta hoon: reschedule ke liye din aur slot (subah/dopahar/shaam) batayein, 6-digit pincode ke saath address dein, online payment link maangein, ya order cancel / human agent se baat karein.",
                "ta": "இந்த டெலிவரிக்கு நான் உதவ முடியும்: மறு அட்டவணைக்கு நாள்/நேரம் (காலை/மதியம்/மாலை) கூறவும், 6 இலக்க பின்கோடுடன் புதிய முகவரி வழங்கவும், ஆன்லைன் கட்டணம் கேட்கவும், அல்லது ரத்து/மனித உதவி கேட்கவும்.",
            },
        )
    if clarify_type == "cancellation_info":
        return _pick(
            lang,
            {
                "en": "Asking about cancellation does not cancel your shipment automatically. If you want to cancel and return it to the seller, say 'Cancel my order' and I will confirm with you first — or share a day/slot to reschedule.",
                "hi": "रद्द करने के बारे में पूछने से आपका ऑर्डर अपने आप रद्द नहीं होता। यदि आप ऑर्डर रद्द करना चाहते हैं, तो 'ऑर्डर रद्द करें' लिखें (हम पहले पुष्टि लेंगे) — या री-शेड्यूल के लिए दिन व समय बताएं।",
                "hinglish": "Cancel ke baare mein puchne se order apne aap cancel nahi hota. Agar aap cancel karna chahte hain toh 'Cancel order' likhein (hum pehle confirm karenge) — ya delivery reschedule ke liye din/slot batayein.",
                "ta": "ரத்து பற்றி கேட்பதால் உங்கள் ஆர்டர் தானாக ரத்து ஆகாது. ஆர்டரை ரத்து செய்ய விரும்பினால் 'ஆர்டர் ரத்து' எனக் கூறவும் (முதலில் உறுதிப்படுத்துவோம்) — அல்லது மறு அட்டவணை செய்ய நாள்/நேரம் தெரிவிக்கவும்.",
            },
        )
    return clarify_delivery(lang)
