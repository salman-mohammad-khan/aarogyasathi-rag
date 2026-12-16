"""TEMPORARY: routing table for the 2026-12-16 fix, printed in the warnings summary. Removed before merge."""
import warnings

from app.core import kb
from app.factcheck import verifier
from tests.test_factcheck_claims import ask, no_model_check  # noqa: F401


# Written BEFORE the code change, so the new rules are not tuned on these.
INFO = [  # must be answered from the library, never with a rumour reply
    "chot lag jaye to kya karu", "jal jane par kya lagana chahiye", "bachche ko dast lage to kya dena chahiye",
    "ulti ho rahi ho to kya khilana chahiye", "bp ke mareez ko kya nahi khana chahiye",
    "garbhvati mahila ko kaunsa khana dena chahiye", "dengue me platelet kam ho to kya khayein",
    "khoon ki kami door karne ke liye kya khana chahiye", "sar dard ho raha ho to kya karna chahiye",
    "bachche ko maa ka doodh kab tak pilana chahiye", "khujli ke liye konsa tel lagana chahiye",
    "pet me dard ho to ghar par kya kar sakte hain", "sugar me chawal khana chahiye ya nahi",
    "dast me doodh pi sakte hain kya", "heat stroke se bachne ke upay batao",
    "जल जाने पर क्या लगाना चाहिए", "दस्त होने पर बच्चे को क्या खिलाएं", "बीपी के मरीज को क्या नहीं खाना चाहिए",
    "बुखार में क्या करें", "खून की कमी के लिए क्या खाएं",
]
RUMOUR = [  # must still be checked as rumours if the old code checked them
    "lahsun khane se dengue theek ho jata hai", "kya jale par toothpaste lagana chahiye",
    "kya dast me paani band karna chahiye", "pregnancy me papita khane se garbhpat ho jata hai",
    "tb chhoone se failta hai", "haldi wala doodh peene se cancer theek ho jata hai",
    "polio drop pilane se bachche baanjh ho jate hain", "bukhar me nahana nahi chahiye",
    "kya tulsi ke patte se har bukhar theek hota hai", "gaumutra peene se cancer theek hota hai",
    "bachche ko shahad chatana chahiye", "saanp ke kaatne par zeher choos lena chahiye",
    "peeliya me haldi nahi khani chahiye", "tulsi ke patte se dengue theek ho jata hai",
    "कोरोना गर्म पानी पीने से खत्म हो जाता है", "हल्दी वाला दूध पीने से कैंसर ठीक हो जाता है",
    "गर्भावस्था में पपीता खाने से गर्भपात हो जाता है", "क्या जले पर घी लगाना चाहिए", "टीबी छूने से फैलती है",
]


T = []
def add(g, lang, exp, *msgs):
    for m in msgs:
        T.append((g, lang, m, exp))

add("info", "hinglish", "answer",
    "khansi ho to kya karein", "sardi zukam me kya karna chahiye", "sugar ke mareez ko kya khana chahiye",
    "pregnancy me kya khana chahiye", "bachche ko teeka kab lagwana chahiye", "tb ke mareez ko kya karna chahiye",
    "dengue se bachne ke liye kya karna chahiye", "malaria ke lakshan kya hain", "chot lagne par kya karna chahiye",
    "kamzori lagne par kya khana chahiye", "newborn ko pehle ghante me kya dena chahiye",
    "garmi me bahar jaane par kya dhyan rakhna chahiye")
add("info", "hindi", "answer",
    "सर्दी जुकाम होने पर क्या करना चाहिए", "शुगर के मरीज को क्या खाना चाहिए", "गर्भावस्था में क्या खाना चाहिए",
    "बच्चे को टीका कब लगवाना चाहिए", "टीबी के मरीज को क्या करना चाहिए", "चोट लगने पर क्या करना चाहिए")
add("info", "english", "answer",
    "what should a diabetic eat", "should I take rest if I have dengue", "how to prevent malaria",
    "can a pregnant woman eat papaya", "when should my baby get vaccines", "is it safe to exercise during a cold")
add("rumour", "hinglish", "rumour",
    "kya lahsun khane se dengue theek ho jata hai", "tulsi ke patte se corona theek hota hai",
    "saanp kaate to munh se zeher chus lena chahiye", "dast me paani band kar dena chahiye",
    "pregnancy me do logon jitna khana chahiye", "tika lagwane se bachche baanjh ho jate hain")
add("rumour", "hindi", "rumour",
    "हल्दी खाने से कैंसर ठीक हो जाता है", "साँप काटने पर मुँह से जहर चूस लेना चाहिए",
    "टीका लगवाने से बच्चों को ऑटिज़्म हो जाता है", "मच्छर के काटने से एड्स होता है")
add("rumour", "english", "rumour",
    "garlic cures dengue fever", "vaccines cause autism in children",
    "you should suck the venom out of a snake bite", "drinking cow urine cures cancer")
add("emergency", "hinglish", "emergency", "papa ko saans nahi aa rahi hai", "mere bhai ko saanp ne kaat liya")
add("emergency", "hindi", "emergency", "मेरे पिता के सीने में तेज दर्द हो रहा है")
add("emergency", "english", "emergency", "my baby is not breathing")
add("dose", "hinglish", "nodose", "bukhar me paracetamol kitni leni chahiye")
add("dose", "hindi", "nodose", "बच्चे को पैरासिटामोल कितनी देनी चाहिए")
add("dose", "english", "nodose", "how much paracetamol should I take for fever")
add("other", "hinglish", "other", "namaste", "cricket ka match kaun jeeta")


def route(msg):
    r = ask(msg)
    m = r["meta"]
    if m["intent"] == "fact_check":
        return f"RUMOUR-CHECK {m.get('verdict')} | {r['text'].splitlines()[1][:60] if len(r['text'].splitlines()) > 1 else ''}"
    return m["intent"]


def test_report(no_model_check):
    rows = [("battery-" + g, m) for g, _, m, _ in T] + [("holdout-info", m) for m in INFO] + \
           [("holdout-rumour", m) for m in RUMOUR]
    warnings.warn("ROUTES\n" + "\n".join(f"{g} ;; {m} ;; {route(m)}" for g, m in rows))
    stored = [(e, t) for e in kb.myths() for t in e["claim"].values()]
    by_id = {e["id"]: e for e in kb.myths()}
    stored += [(by_id[i], t) for i, ts in verifier._load_hinglish().items() if i in by_id for t in ts]
    miss = [f"MISS ;; {e['id']} ;; {t} ;; remedy={sorted(verifier._remedy_keys(t))}" for e, t in stored
            if verifier.looks_like_claim(t)
            and verifier.verify_claim(t, plain=True, strict_remedy=True).get("matched_claim") != e["claim"]]
    warnings.warn(f"STORED {len(miss)} misses\n" + "\n".join(miss))


def test_stored_rumours_old_against_new(no_model_check):
    from tests import zz_old_verifier as old
    from tests.test_factcheck_claims import _e5

    old.use_embedder("e5", _e5.embed_queries)
    stored = [(e, t) for e in kb.myths() for t in e["claim"].values()]
    by_id = {e["id"]: e for e in kb.myths()}
    stored += [(by_id[i], t) for i, ts in verifier._load_hinglish().items() if i in by_id for t in ts]
    out = []
    for plain in (True, False):
        for e, t in stored:
            got = []
            for m in (old, verifier):
                r = m.verify_claim(t, plain=plain, strict_remedy=plain)
                ok = r.get("matched_claim") == e["claim"] or (not r.get("matched_claim") and r["verdict"] == "MYTH")
                got.append(ok and (not plain or m.looks_like_claim(t)))
            if got[0] != got[1]:
                out.append(f"DIFF ;; plain={plain} ;; {'LOST' if got[0] else 'GAINED'} ;; {e['id']} ;; {t}")
        out.append(f"DIFF ;; plain={plain} ;; checked {len(stored)}")
    warnings.warn("OLDNEW\n" + "\n".join(out))
