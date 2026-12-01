"""Deterministic, offline reply interpreter. Used (a) when no LLM is configured, (b) as the fallback when
the LLM is unavailable or returns invalid output, and (c) as the baseline in the evaluation harness.
It prefers *unsure* over *wrong*: anything it cannot read confidently becomes a clarification."""
from __future__ import annotations
import re
from .schema import Interpretation, DietaryItem
from .dietary import PATTERNS, NEG_CTX

NUM = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
       "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "a": 1, "an": 1, "single": 1, "couple": 2, "pair": 2}
NUMTOK = r"(?:\d{1,2}|" + "|".join(k for k in NUM if k not in ("a", "an", "single", "couple", "pair")) + r")"
REL_SING = (r"wife|husband|partner|spouse|fianc[eé]e?|girlfriend|boyfriend|friend|colleague|guest|kid|child|son|daughter|"
            r"mother|father|mom|dad|brother|sister|assistant|date|manager|boss|teammate|team mate|associate|person|plus[- ]?one|"
            r"mum|aunt|uncle|cousin|nephew|niece|client|driver|secretary|pa")
REL_PLUR = (r"friends|colleagues|guests|kids|children|sons|daughters|parents|people|persons|associates|"
            r"cousins|clients|teammates|relatives|family|folks")

DNC_RX = re.compile(
    r"(?:do(?:n't| not)|please do(?:n't| not)|never|stop|no more|no further)\s+(?:\w+\s+){0,3}?(?:e-?mail|mail|contact|message|write|send|ping|bother|remind|follow)|"
    r"\bunsubscribe\b|remove (?:me|my (?:e-?mail|address|name)) from|take me off|leave me alone|opt[- ]?out|"
    r"stop (?:e-?mail|contact|messag|send|remind)\w*|no (?:further|more) (?:e-?mail|contact|communication|message|reminder)\w*|"
    r"do not (?:e-?mail|contact)|don'?t (?:e-?mail|contact)", re.I)

DECLINE_RX = [
    re.compile(r"\b(?:can(?:'|no)?t|cannot|can not|won'?t|will not|unable|not able|couldn'?t|wouldn'?t be able)\b[^.;!?]{0,30}\b(?:attend|make it|come|join|be there|be present|be able|participate|do it|manage)\b", re.I),
    re.compile(r"\b(?:not|n't)\s+(?:going to\s+|gonna\s+|be\s+)?(?:attending|coming|joining|going|there|available|able)\b", re.I),
    re.compile(r"\b(?:decline|regret|regrets|apolog(?:y|ies|ise|ize))\b", re.I),
    re.compile(r"\b(?:pass on|skip this|have to miss|will miss|must miss|going to miss|have to give (?:it )?a miss|sit this one out|give it a miss)\b", re.I),
    re.compile(r"\b(?:won'?t|will not) be (?:attending|there|coming|joining|present)\b", re.I),
    re.compile(r"\bunfortunately\b[^.;!?]{0,40}\b(?:no|not|cannot|can'?t|unable|clash|conflict)\b", re.I),
    re.compile(r"\b(?:previous|prior|other) (?:commitment|engagement|plans)\b", re.I),
    re.compile(r"^\s*(?:no|nope|nah)\s*(?:[.,!]|$|thanks|thank you|sorry|i\b|we\b|unfortunately)", re.I),
    re.compile(r"\b(?:i'?m|i am|we'?re|we are) out\b", re.I),
    re.compile(r"\bnot (?:possible|feasible) (?:for me|to attend)\b", re.I),
]
ACCEPT_RX = [
    re.compile(r"\b(?:yes|yep|yeah|yup|yess+|sure|absolutely|definitely|certainly|of course)\b", re.I),
    re.compile(r"\b(?:attend(?:ing)?|coming|joining|present)\b", re.I),
    re.compile(r"\b(?:can|could|will be able to|able to) (?:come|attend|make it|join|be there)\b", re.I),
    re.compile(r"\bcount (?:me|us) in\b", re.I),
    re.compile(r"\b(?:i'?ll|i will|we'?ll|we will|i shall)\s+(?:definitely\s+|surely\s+|certainly\s+)?(?:be there|be present|be attending|be coming|come|attend|join|make it|be joining)\b", re.I),
    re.compile(r"\b(?:happy|glad|delighted|pleased|looking forward|excited) to\b|\blooking forward\b", re.I),
    re.compile(r"\bi'?m in\b|\bwe'?re in\b|\bsee you\b|\bconfirm(?:ed|ing)?\b[^.;!?]{0,20}\b(?:attendance|rsvp|presence|my seat|our seats?)\b", re.I),
    re.compile(r"\b(?:rsvp|accept)(?:ing|ed)?\b[^.;!?]{0,10}\byes\b|\baccept(?:ed|ing)?\b", re.I),
]
MAYBE_RX = [
    re.compile(r"\b(?:maybe|may be|perhaps|possibly|unsure|undecided|tentative(?:ly)?|not (?:yet )?(?:sure|certain|decided|confirmed)|uncertain|"
               r"can'?t say|cannot say|not definite|50[- /]50|fifty[- ]fifty|touch and go|up in the air)\b", re.I),
    re.compile(r"\b(?:might|could be able|may be able|may|hope to|hopefully|fingers crossed|will try|i'?ll try|try to)\b", re.I),
    re.compile(r"\b(?:let me (?:check|see|confirm|get back|think|revert)|will (?:let you know|get back|revert|confirm later)|"
               r"i'?ll (?:let you know|get back|revert|confirm|check)|i will (?:confirm|check)|get back to you|confirm (?:later|soon|tomorrow|closer)|"
               r"depends|depending|need to check|have to check|checking (?:my|with)|check my (?:calendar|schedule|diary)|"
               r"yet to confirm|to be confirmed|tbc|decide later|will decide|let you know)\b", re.I),
    re.compile(r"\b(?:probably|most likely|likely|should be able|think so|i think|i guess)\b", re.I),
]
HEDGE_ONLY_ABOUT_PLUS = re.compile(r"(?:confirm|let you know|get back)[^.;!?]{0,40}(?:plus|number|headcount|guests?|diet|who|whether (?:my|i) (?:wife|husband|partner)|names?)", re.I)
STRONG_HEDGE = re.compile(r"\b(?:probably|most likely|likely|should be able|i think|i guess|hopefully|might|may|try|tentative(?:ly)?|not (?:yet )?(?:sure|confirmed|certain|decided)|unsure|can'?t promise)\b", re.I)
THIRD_PARTY = re.compile(r"\b(?:my|his|her|their)\s+(?:" + REL_SING + "|" + REL_PLUR + r")\b|\b(?:he|she|they)\b", re.I)
NO_DIET_RX = re.compile(r"\b(?:no|nil|zero|without any)\s+(?:special\s+|specific\s+)?(?:dietary|diet|food|allerg\w*|restriction\w*|requirement\w*|preference\w*)|"
                        r"\b(?:eat|eats) (?:everything|anything)\b|\banything (?:is|works|will do)\b|\bnothing special\b|\bno (?:issues|problem) with food\b|\bnot (?:fussy|picky)\b|"
                        r"\bno dietary\b|\bnone\b(?= (?:for|dietary|diet))|\bno allergies\b|\bno restrictions\b", re.I)
NO_PLUS_RX = re.compile(r"\b(?:just me|only me|only myself|myself only|by myself|on my own|alone|solo|no plus[- ]?one|not bringing (?:anyone|anybody|a guest|any ?one)|"
                        r"no guests?|without (?:a |any )?(?:guest|plus)|coming solo|just myself|only i\b|it'?s just me|will be alone|flying solo|nobody else|no one else)\b", re.I)
PARTY_WIDE = re.compile(r"\b(?:we(?:'re| are)?\s+(?:all|both)|all of us|both of us|everyone|the (?:whole|entire) (?:group|party)|all (?:vegetarian|vegan|jain)|both (?:vegetarian|vegan|jain)|us both|we both)\b", re.I)


def _num(tok: str | None) -> int | None:
    if tok is None:
        return None
    tok = tok.lower()
    if tok.isdigit():
        return int(tok)
    return NUM.get(tok)


def _clauses(text: str, fine: bool = False) -> list[str]:
    seps = r"[.;!?\n]+|\bbut\b|\bhowever\b|\balthough\b|\bthough\b" + (r"|," if fine else "")
    parts = re.split(seps, text, flags=re.I)
    return [p.strip() for p in parts if p and p.strip()]


def _plus_ones(text: str, clauses: list[str]) -> tuple[int | None, bool, str]:
    """Returns (plus_ones or None, uncertain, note)."""
    # Total-party statements: "we are three people", "party of 4", "2 of us"
    m = re.search(r"\b(?:we(?:'re| are| will be|'ll be| shall be)|there (?:will|would) be|party of|group of|a total of|total of|table for|seats? for|reservation for|book(?:ing)? for)\s+(" + NUMTOK + r")\b", text, re.I)
    if not m:
        m2 = re.search(r"\b(" + NUMTOK + r")\s+(?:of us|people|persons|pax|in total|in all)\b", text, re.I)
        if m2 and not re.search(r"\b(?:bring|bringing|plus|extra|additional|more)\b[^.;!?]{0,12}$", text[:m2.start()], re.I):
            m = m2
    if m:
        n = _num(m.group(1))
        if n is not None and 1 <= n <= 21:
            return n - 1, False, f"party total {n}"
    if NO_PLUS_RX.search(text):
        return 0, False, "explicitly alone"
    total = 0
    found = False
    uncertain = False
    notes = []
    m = re.search(r"\+\s*(\d{1,2})\b", text)
    if m:
        return int(m.group(1)), False, f"+{m.group(1)}"
    for cl in clauses:
        # skip clauses where a third party is *declining* (e.g. "my wife can't make it")
        if THIRD_PARTY.search(cl) and any(rx.search(cl) for rx in DECLINE_RX[:2]) and not re.search(r"\b(?:i|we)\b[^.;!?]{0,20}\b(?:bring|come|attend)", cl, re.I):
            return 0, False, "plus-one declined"
        trig = re.search(r"\b(?:bring(?:ing)?|brought|plus|with|accompan\w+|along|joined by|coming with|come with|take|taking|and my|\bi and my|me and my|have|having|extra|additional|another)\b", cl, re.I)
        if not trig:
            continue
        tail = cl[trig.start():]
        # plus one / plus two
        mp = re.search(r"\bplus\s+(" + NUMTOK + r"|a|an)\b(?!\s+(?:point|minus))", tail, re.I)
        if mp:
            n = _num(mp.group(1)) or 0
            total += n; found = True; notes.append(f"plus {n}")
            continue
        if re.search(r"\bplus[- ]?one\b|\b\+1\b", tail, re.I):
            total += 1; found = True; notes.append("plus one"); continue
        # enumerate relationship/guest nouns after the trigger
        for e in re.finditer(r"\b(?:(" + NUMTOK + r"|a|an|another|one more|one other)\s+(?:more\s+|other\s+|additional\s+|extra\s+)?)?(?:of\s+)?(?:my\s+|our\s+)?(" + REL_PLUR + "|" + REL_SING + r")\b", tail, re.I):
            tok, noun = e.group(1), e.group(2).lower()
            if noun in ("plus-one", "plusone", "plus one") and tok is None:
                total += 1; found = True; continue
            n = _num(tok.split()[0]) if tok else None
            if tok and tok.lower().startswith("another"):
                n = 1
            plural = noun in REL_PLUR.split("|")
            if n is None:
                if plural:
                    uncertain = True; found = True; notes.append(f"unquantified '{noun}'")
                    continue
                n = 1
            elif not plural and n > 1:
                n = 1
            total += n; found = True; notes.append(f"{n} {noun}")
        # "with my wife and two kids": the 'and' list is covered by the loop above
        mg = re.search(r"\b(?:bring(?:ing)?|with|plus)\s+(" + NUMTOK + r")\b(?!\s*(?:p\.?m|a\.?m|:))", tail, re.I)
        if mg and not notes:
            n = _num(mg.group(1)) or 0
            total += n; found = True; notes.append(f"{n} extra")
    if found:
        return total, uncertain, "; ".join(notes)
    return None, False, ""


def _dietary(text: str, party_wide: bool) -> list[DietaryItem]:
    t = re.sub(r"\bnon[- ]?veg\w*", " ", text, flags=re.I)
    items: dict[str, DietaryItem] = {}
    for label, rx in PATTERNS:
        for m in re.finditer(rx, t, re.I):
            pre = t[max(0, m.start() - 22):m.start()]
            if NEG_CTX.search(pre) and not re.search(r"allerg", pre, re.I):
                continue
            if re.search(r"\b(?:any|no) (?:dietary|food) (?:requirements?|restrictions?|preference)", pre + m.group(0), re.I):
                continue
            # clause for raw text
            s = t.rfind(".", 0, m.start()) + 1
            e = t.find(".", m.end())
            raw = t[s: e if e != -1 else len(t)].strip()[:300]
            if label not in items:
                items[label] = DietaryItem(label=label, persons=None if party_wide else 1, raw=raw)
            break
    # generic "allergic to X"
    for m in re.finditer(r"allerg(?:ic|y|ies)\s+(?:to|of)\s+([a-z][a-z \-]{1,28}?)(?=[.,;!?\n]| and | but |$)", t, re.I):
        term = m.group(1).strip()
        if any(re.search(rx, term, re.I) for _, rx in PATTERNS):
            continue
        label = f"{term.title()} allergy"
        items.setdefault(label, DietaryItem(label=label, persons=None if party_wide else 1, raw=m.group(0)))
    return list(items.values())


def interpret(body: str, context: dict | None = None) -> Interpretation:
    text = " ".join((body or "").replace("’", "'").replace("‘", "'").split())
    low = text.lower()
    if not low:
        return Interpretation(attendance="UNCLEAR", needs_clarification=True, confidence=0.1,
                              rationale="Empty reply.", interpreter="rules")
    clauses = _clauses(low)

    dnc = bool(DNC_RX.search(low))
    # remove the DNC sentence from attendance analysis ("please don't contact me" is not a decline)
    att_text = DNC_RX.sub(" ", low) if dnc else low

    # --- attendance signals (clause level so third-party declines are ignored) ---
    att_clauses = _clauses(att_text, fine=True)
    dec = acc = may = False
    third_party_decline = False
    for cl in att_clauses:
        d = any(rx.search(cl) for rx in DECLINE_RX)
        if d and THIRD_PARTY.search(cl) and not re.search(r"\b(?:i|we)\b[^.;!?]{0,25}\b(?:can'?t|cannot|won'?t|unable|not)\b", cl):
            third_party_decline = True
            d = False
        # a dietary-only "no dairy, please" must not look like a decline
        if d and re.match(r"^\s*(?:no|nope)\b", cl) and any(re.search(rx, cl, re.I) for _, rx in PATTERNS):
            d = False
        dec = dec or d
        a = any(rx.search(cl) for rx in ACCEPT_RX)
        # "I cannot attend" contains the word attend; do not count accept in a declining clause
        if a and d:
            a = bool(re.search(r"\b(?:yes|yep|yeah|sure|absolutely|definitely|count (?:me|us) in)\b", cl))
        # 'not attending' etc. should not count as accept
        acc = acc or a
        m_ = any(rx.search(cl) for rx in MAYBE_RX)
        if m_ and re.search(r"\bmay\b", cl) and not re.search(r"\bmay\s+(?:be|not|or|have|come|attend|join|make|bring|not)\b", cl):
            m_ = any(rx.search(cl) for rx in (MAYBE_RX[0], MAYBE_RX[2], MAYBE_RX[3]))
        if m_ and HEDGE_ONLY_ABOUT_PLUS.search(cl):
            m_ = bool(STRONG_HEDGE.search(cl))
        may = may or m_

    # plus ones / party
    plus, plus_uncertain, plus_note = _plus_ones(att_text, _clauses(att_text))
    party_wide = bool(PARTY_WIDE.search(att_text)) or (plus is not None and plus >= 1 and re.search(r"\b(?:we|us|both)\b[^.;!?]{0,30}(?:vegetarian|vegan|jain|halal|kosher|gluten|dairy)", att_text) is not None)
    diet = _dietary(att_text, party_wide)
    no_diet = bool(NO_DIET_RX.search(att_text)) and not diet

    bringing_signal = plus is not None and (plus >= 1 or "explicitly" not in plus_note) and plus >= 1
    notes: list[str] = []
    contradictory = False
    needs = False

    if dec and (acc or may) and not (may and not acc and not re.search(r"\b(?:yes|sure)\b", att_text)):
        # positive and negative attendance signals in one reply
        if dec and acc:
            contradictory = True
    attendance: str
    conf: float
    if contradictory:
        attendance, conf = "UNCLEAR", 0.85
        notes.append("reply contains both attending and declining statements")
        needs = True
    elif dec and may:
        attendance, conf = "MAYBE", 0.75
        notes.append("decline and hedging language; not definitive")
        needs = True
    elif dec:
        attendance, conf = "DECLINED", 0.95
        notes.append("decline language")
    elif may and acc and not re.search(r"\b(?:yes|definitely|absolutely|count (?:me|us) in|i'?ll be there|we'?ll be there)\b", att_text):
        attendance, conf = "MAYBE", 0.85
        notes.append("hedged acceptance")
        needs = True
    elif may and acc:
        # strong yes plus hedge on something else, e.g. headcount
        if STRONG_HEDGE.search(att_text) and not HEDGE_ONLY_ABOUT_PLUS.search(att_text):
            attendance, conf = "MAYBE", 0.8
            notes.append("acceptance mixed with hedging (probably/might)")
            needs = True
        else:
            attendance, conf = "ATTENDING", 0.8
            notes.append("acceptance; hedge refers to guests/diet only")
    elif may:
        attendance, conf = "MAYBE", 0.9
        notes.append("uncertain / will confirm later")
        needs = True
    elif acc:
        attendance, conf = "ATTENDING", 0.96
        notes.append("acceptance language")
    elif bringing_signal:
        attendance, conf = "ATTENDING", 0.82
        notes.append("bringing guests implies attending")
    elif plus == 0 and "party total" in plus_note:
        attendance, conf = "ATTENDING", 0.82
        notes.append("party total of one implies attending")
    else:
        attendance, conf = "UNCLEAR", 0.5 if (diet or no_diet or plus is not None) else 0.3
        notes.append("no clear statement about attending")
        needs = True

    if attendance == "ATTENDING" and plus_uncertain:
        conf = min(conf, 0.55)
        needs = True
        notes.append("number of additional guests is unclear")
    if attendance == "ATTENDING" and third_party_decline and plus is None:
        plus = 0
    if attendance == "ATTENDING" and plus_note:
        notes.append(f"plus-ones: {plus_note}")
    if attendance != "ATTENDING":
        # we do not read plus-ones/dietary into a non-attending reply
        plus_out = None if attendance in ("MAYBE", "UNCLEAR") else 0
    else:
        plus_out = plus
    if dnc:
        notes.append("do-not-contact request")
    return Interpretation(
        attendance=attendance, plus_ones=plus_out if plus_out is None else min(plus_out, 20),
        dietary_requirements=diet if attendance in ("ATTENDING", "MAYBE", "UNCLEAR") else [],
        no_dietary_requirements=no_diet and attendance == "ATTENDING",
        needs_clarification=needs, contradictory=contradictory, do_not_contact=dnc,
        confidence=round(conf, 2), rationale="; ".join(notes)[:400], interpreter="rules")
