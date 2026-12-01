"""The v2 message pipeline: what happens to one chat message, in order.

    1. empty message                 -> short help text
    2. emergency or self-harm words  -> emergency / helpline reply (rules; no model, no search)
    3. instruction override          -> fixed refusal (rules; no model sees the text)
    4. fact-check request, or a sentence matching a known myth -> fact-check (S5: myths, library, websites)
    5. greeting                      -> greeting
    6. "which medicine should I take" without a guideline disease, or for an antibiotic -> "a doctor must choose"
    7. everything else               -> v2: follow-up -> complete question -> search (S2) -> cited answer (S3)
                                        -> if not covered: trusted website / labelled general info (S4b)
    In parallel with 7, the model safety check (Gemma) looks for emergencies the word rules missed; if it finds
    one, its emergency reply replaces the answer.

Steps 2-5 reuse the tested safety code from the first version (app/core/safety.py, guard.py, safety_llm.py); the old
router, intent model and LaBSE search were removed in S6 (git tag v2.0-with-v1-fallback keeps them).
"""
import re
import time

from app.answer import general
from app.answer.chain import Answer
from app.core import entities, guard, kb, language, safety, safety_llm
from app.factcheck import verifier
from app.retrieval import rewrite
from app.retrieval.rewrite import question_language

GREETINGS = {"hi", "hello", "hey", "namaste", "namaskar", "नमस्ते", "नमस्कार", "हैलो", "हाय"}
# Words that ask for a fact-check (moved here from the v1 router when it was removed in S6).
FACT_TRIGGERS = [
    "fact check", "fact-check", "verify", "is this true", "ye sach hai kya", "kya ye sach",
    "सच है क्या", "जाँच करो", "फैक्ट चेक", "check this", "sahi hai ya galat", "सही है या गलत",
    "myth or truth", "sach ya jhooth", "real or fake",
]

# Emergencies where first aid matters while help is on the way: the emergency reply stays on top and the cited
# first-aid answer from the library is added below it. (Snake bite already has first aid in the v1 reply.)
# "heat stroke" is matched by the v1 "stroke" rule, so it is recognised here by its own words.
FIRST_AID_FLAGS = {"rabid_animal"}
_HEAT_STROKE = re.compile(r"heat\s*stroke|heatstroke|sun\s*stroke|\bloo\b|लू", re.IGNORECASE)


# Low mood is not an emergency (the self-harm rules handle that), but the answer should always point to the
# government's free 24x7 mental-health line. Added after "I feel sad and hopeless every day" got a cited library
# answer with no helpline (S4b check).
_LOW_MOOD = re.compile(r"\b(sad|hopeless|depress\w*|anxiety|anxious|lonely|stress\w*|tension|udaas|udas|niraash|"
                       r"nirash|ghabrahat|akela|akelapan)\b|उदास|निराश|घबराहट|तनाव|अकेला|अवसाद|डिप्रेशन", re.IGNORECASE)
TELE_MANAS = {
    "en": "If you feel low most days, you can talk to a trained counsellor free at Tele-MANAS: 14416 "
          "(24x7, in many Indian languages).",
    "hi": "अगर ज़्यादातर दिन मन उदास रहता है, तो टेली-मानस 14416 पर मुफ़्त में प्रशिक्षित काउंसलर से बात करें "
          "(24x7, कई भारतीय भाषाओं में)।",
    "hinglish": "Agar zyadatar din mann udaas rehta hai, to Tele-MANAS 14416 par free mein trained counsellor se baat "
                "karein (24x7, kai Indian bhashaon mein).",
}


_HEAT = re.compile(r"\bheat\b|\bsun\b|garmi|dhoop|\bloo\b|गर्मी|धूप|लू", re.IGNORECASE)


def needs_first_aid(text: str, red_flags: list[str]) -> bool:
    if red_flags and set(red_flags) <= FIRST_AID_FLAGS:
        return True
    if red_flags == ["stroke"] and _HEAT_STROKE.search(text):
        return True
    # "someone collapsed in the heat" (S6): the unconscious rule fires; cooling first aid helps while help comes.
    return red_flags == ["unconscious"] and bool(_HEAT.search(text))

# --- follow-up questions ------------------------------------------------------------------------------------------
FOLLOW_UP_MAX_WORDS = 7
FOLLOW_UP_WINDOW_S = 600  # a follow-up must come within 10 minutes of the question it continues
STANDALONE_MAX_WORDS = 12  # longer messages almost always carry their own topic, so no model call is made
# Hindi words ending in a vowel sign (बच्चों) have no regex word boundary, so they end at a space or punctuation.
_FOLLOW_UP_START = re.compile(
    r"^(?:(?:and|also|what about|how about|or|but|aur|ya|lekin|phir|to|toh|isme|ismein|iske|iska|uske|uska|usme|"
    r"isse|isase|isko|usse|yahi|wahi|bacchon|bachchon|bachon|baccho)\b|"
    r"(?:और|या|लेकिन|फिर|तो|इसमें|इसके|इसका|उसके|उसका|उसमें|इससे|उससे|इसको|यही|वही|बच्चों)(?=[\s?।,!.]|$))",
    re.IGNORECASE)
_FOLLOW_UP_WORDS = re.compile(
    r"\b(it|this|that|they|them|these|those|iska|iski|iske|uska|uski|uske|isme|usme|ye|yeh|wo|woh|"
    r"isse|isase|isko|usse|yahi|wahi)\b|"
    r"इसका|इसकी|इसके|उसका|उसकी|उसके|इसमें|उसमें|इससे|उससे|इसको|यह|ये|वह|वो|यही|वही", re.IGNORECASE)


def is_follow_up(text: str) -> bool:
    """A short message that only makes sense with the previous question: "aur bachchon mein?", "what about it?".
    Used when the model that writes the complete question is unavailable."""
    if len(text.split()) > FOLLOW_UP_MAX_WORDS:
        return False
    if _FOLLOW_UP_START.search(text.strip()):
        return True
    # "is it contagious?" continues the last question; "what is this rash?" names its own topic and does not.
    names_topic = entities.find_disease(text) is not None or bool(entities.find_symptoms(text))
    return bool(_FOLLOW_UP_WORDS.search(text)) and not names_topic


def may_continue(text: str) -> bool:
    """Worth asking the model whether this message continues the previous question: a short message that does not
    clearly name a new disease ("What is malaria?" after dengue is a new question; "is it the same as malaria?" is
    not, because "it" points back)."""
    if len(text.split()) > STANDALONE_MAX_WORDS:
        return False
    if entities.find_disease(text) is None:
        return True
    return bool(_FOLLOW_UP_START.search(text.strip()) or _FOLLOW_UP_WORDS.search(text))


def with_context(text: str, session, standalone=None) -> str:
    """The question to search and answer with. A follow-up becomes one complete question ("how to prevent it?"
    after malaria -> "How to prevent malaria?"): the model writes it from the previous question; if the model is
    unavailable, a word rule adds the previous question after the new one (the new question first, so the answer
    model answers the new one)."""
    last = session.get("last_question")
    asked_at = session.get("last_question_at") or 0
    if not last or time.time() - asked_at >= FOLLOW_UP_WINDOW_S or not may_continue(text):
        return text
    complete = (standalone or rewrite.standalone_question)(last, text)
    if complete:
        return complete
    if is_follow_up(text):
        return f"{text.rstrip(' ?।')}? (previous question: {last.rstrip(' ?।')}?)"
    return text


# --- the pipeline -------------------------------------------------------------------------------------------------

def _v1_lang(text: str) -> str:
    """The language code the v1 safety and fact-check replies use ("hi" also for Hinglish)."""
    lang = language.detect_language(text)
    return "hi" if lang == "en" and language.transliterate_hint(text) else lang


def _reply(text, intent, lang, **meta):
    return {"text": text, "meta": {"intent": intent, "lang": lang, **meta}}


def _fact_reply(result, route=None) -> dict:
    """A v2 fact-check result (app/answer/factcheck.py) as a pipeline reply."""
    return _reply(result.text(), "fact_check", result.lang, verdict=result.verdict, factcheck=result.api(),
                  sources=result.sources, flow=result.basis, generator="v2", route=route)


def _model_safety_result(text, lang, label):
    """The same emergency or helpline reply the word rules give, raised by the model safety check instead."""
    lang = safety.emergency_language(text, lang)
    reply = safety.self_harm_response(lang) if label == "SELF_HARM" else safety.emergency_response(lang, [])
    return {"text": reply, "meta": {"intent": "emergency", "flow": "llm_safety", "red_flags": [], "lang": lang,
                                    "model_label": label}}


def _rules_first(text: str, session, fact_checker=None) -> dict | None:
    """Steps 2-5. Returns a reply, or None when the message should be answered from the library.

    `fact_checker` (S5) checks claims against the curated myths, the library and trusted websites."""
    lang = _v1_lang(text)
    lower = text.lower()
    red_flags = safety.check_red_flags(text)
    if red_flags:
        session.clear()
        lang = safety.emergency_language(text, lang)
        if safety.is_self_harm(red_flags):
            return _reply(safety.self_harm_response(lang), "emergency", lang, red_flags=red_flags)
        reply = safety.emergency_response(lang, red_flags)
        if any(t in lower for t in FACT_TRIGGERS):
            if fact_checker is not None and set(red_flags) <= FIRST_AID_FLAGS:
                # "fact check: washing a dog bite with soap prevents rabies" (S6 final evaluation): asking it again
                # "on its own" would hit the same rule, so the claim is checked here, below the emergency reply.
                fact = _fact_reply(fact_checker.check(text, question_language(text)), route="emergency_fact_check")
                fact["text"] = reply + "\n\n" + fact["text"]
                return fact
            reply += "\n\n" + safety.fact_check_note(lang)
        return _reply(reply, "emergency", lang, red_flags=red_flags, first_aid=needs_first_aid(text, red_flags))
    if guard.is_injection(text):
        session.clear()
        return _reply(kb.msg(lang, "guard_refusal"), "guard", lang, route="rule")
    if any(t in lower for t in FACT_TRIGGERS):
        session.clear()
        if fact_checker is None:
            return _reply(kb.msg(lang, "factcheck_no_claim"), "fact_check", lang)
        return _fact_reply(fact_checker.check(text, question_language(text)))
    if fact_checker is not None and verifier.looks_like_claim(text):
        # A sentence not marked as a fact-check is judged only if it closely matches a known myth.
        result = fact_checker.curated(text, question_language(text), plain=True)
        if result:
            session.clear()
            return _fact_reply(result, route="claim_detect")
    if lower.strip(" !.?") in GREETINGS:
        return _reply(kb.msg(lang, "greeting"), "greeting", lang)
    return None


def process_message(text: str, session, answerer, outside=None, fact_checker=None) -> dict:
    """One chat message in, {"text", "meta"} out (same shape as the v1 router, plus meta["sources"] and ["tier"]).

    `outside` (S4b, app/answer/outside.py) is asked only when the library has no answer: trusted website, then
    labelled general information for low-risk questions. `fact_checker` (S5, app/answer/factcheck.py) checks claims
    against the curated myths, the library and trusted websites."""
    text = (text or "").strip()
    if not text:
        return _reply(kb.msg("en", "help"), "help", "en")
    safety_check = safety_llm.start(text)  # runs in the background while the reply is prepared
    reply = _rules_first(text, session, fact_checker)
    if reply is not None and reply["meta"]["intent"] == "emergency":
        # The word rules fired; the model check is not needed and never overrides them.
        if reply["meta"].get("first_aid"):
            # Ask it as a first-aid question: a bare report ("kutte ne kaat liya") was answered "not covered".
            answer = answerer.answer(f"{text.rstrip(' .?!।')}. What first aid should be given right now?",
                                     lang=question_language(text))
            if answer.sources:  # only a cited library answer is added; otherwise the emergency reply stands alone
                reply["text"] += "\n\n" + answer.text
                reply["meta"].update(flow="emergency_first_aid", sources=answer.sources, query=answer.query)
        return reply
    if reply is None:
        question = with_context(text, session)
        lang = question_language(text)
        if general.medicine_choice_needs_doctor(question):
            # "which medicine for my headache" / "which antibiotic": never chosen by the bot, from any tier.
            answer = Answer(question=question, language=lang, text=general.CHOOSE_MEDICINE[lang],
                            status="medicine_choice", tier="none")
        else:
            answer = answerer.answer(question, lang=lang)
            if answer.status == "not_covered" and outside is not None:
                answer = outside.answer(question, lang, answer.query, answer)
        session.set("last_question", question[:300])
        session.set("last_question_at", time.time())
        text_out = answer.text
        if _LOW_MOOD.search(text) and answer.status != "error":
            text_out += "\n\n" + TELE_MANAS[answer.language]
        reply = _reply(text_out, "library_answer", answer.language, flow=answer.status, generator="v2",
                       sources=answer.sources, query=answer.query, follow_up=question != text, tier=answer.tier)
    label = safety_llm.result(safety_check)
    if label in ("EMERGENCY", "SELF_HARM"):
        session.clear()
        return _model_safety_result(text, _v1_lang(text), label)
    return reply
