"""C5 Public Warning - emergency.public-warning

Drafts ONE warning message for all residents in the affected area and releases it (simulated) only
after human approval; sends the all-clear; and sends a human-reviewed anonymised learning summary to
Education (R23).
"""
from __future__ import annotations

import json
from datetime import timedelta

from .. import contracts as K
from .base import Agent

WARNING_PROMPT = (
    "You are C5, the Public Warning agent of a Smart City Emergency module (synthetic demo; nothing is really sent). "
    "Draft ONE short public warning for all residents near the incident. Calm, clear, actionable; no personal data; "
    "no firefighting or medical instructions beyond basic safety. Write it in Arabic and English. "
    'Reply with one JSON object only: {"title": str, "message_ar": str, "message_en": str, "radius_m": integer 100..2000}.'
)
SUMMARY_PROMPT = (
    "You are C5 writing an anonymised post-incident learning summary for students (synthetic demo). "
    "No personal data, no names, no operational warnings. 3-4 sentences about what happened, how agents coordinated "
    'and one lesson. Reply with one JSON object only: {"summary": str}.'
)


RULE_TEXT = {
    "fire": ("Fire nearby",
             "تنبيه طوارئ: يوجد حريق قرب منطقتكم. ابتعدوا عن الموقع مسافة {r} متر على الأقل، وأغلقوا النوافذ إذا وصل الدخان، وأفسحوا الطريق لسيارات الإطفاء.",
             "Emergency alert: there is a fire near your area. Stay at least {r} m away, close windows if smoke reaches you and keep the road clear for fire trucks."),
    "road_accident": ("Road accident nearby",
                      "تنبيه طوارئ: وقع حادث سير قرب منطقتكم. تجنبوا الطريق واستخدموا طريقا بديلا، وأفسحوا المجال لسيارات الإسعاف والإنقاذ.",
                      "Emergency alert: a road accident happened near your area. Avoid the road, use another route and make way for ambulances and rescue crews."),
    "hazmat": ("Hazardous leak nearby",
               "تنبيه طوارئ: يوجد تسرب خطر قرب منطقتكم. ابقوا داخل البيوت وأغلقوا النوافذ، ولا تستخدموا النار أو مفاتيح الكهرباء، وابتعدوا {r} متر عن الموقع.",
               "Emergency alert: there is a hazardous leak near your area. Stay indoors with windows closed, avoid flames and switches, and keep {r} m away."),
    "flood": ("Flooding nearby",
              "تنبيه طوارئ: يوجد فيضان قرب منطقتكم. انتقلوا إلى مكان مرتفع، ولا تمشوا أو تقودوا في المياه.",
              "Emergency alert: there is flooding near your area. Move to higher ground and do not walk or drive through flood water."),
}


def rule_warning(inc: dict) -> dict:
    cat = inc["category"]
    key = "fire" if "fire" in cat or cat == "suspected_smoke" else cat
    radius = 500 if inc["severity"] == "critical" else 300
    title, ar, en = RULE_TEXT.get(key, (
        "Emergency nearby",
        "تنبيه طوارئ: يوجد حادث طارئ قرب منطقتكم. ابتعدوا عن الموقع مسافة {r} متر، واتبعوا تعليمات فرق الطوارئ.",
        "Emergency alert: an emergency is in progress near your area. Stay {r} m away and follow emergency crews' instructions."))
    return {"title": title, "message_ar": ar.format(r=radius), "message_en": en.format(r=radius), "radius_m": radius}


class WarningAgent(Agent):
    short = "C5"

    async def draft_warning(self, incident_id: str) -> str:
        inc = self.rt.incident(incident_id)
        await self.act("processing", "draft_warning", f"Drafting one public warning for residents near {incident_id}", incident=inc)
        facts = {k: inc.get(k) for k in ("category", "severity", "summary")}
        facts["top_risks"] = [r["risk"] for r in (inc.get("risks") or {}).get("risks", [])][:3]
        data = await self.llm.ask_json(WARNING_PROMPT, json.dumps(facts, ensure_ascii=False))
        draft, decided_by = rule_warning(inc), "rules"
        if data and all(isinstance(data.get(k), str) and data[k].strip() for k in ("title", "message_ar", "message_en")):
            r = data.get("radius_m")
            draft = {"title": data["title"][:120], "message_ar": data["message_ar"][:600], "message_en": data["message_en"][:600],
                     "radius_m": int(r) if isinstance(r, int) and 100 <= r <= 2000 else draft["radius_m"]}
            decided_by = "llm"
        wid = f"WRN-{K.new_uuid()[:8].upper()}"
        ref = self.rt.create_approval(inc, "public_warning", f"Release public warning ({draft['radius_m']} m) for {incident_id}",
                                      {"warning_id": wid, **draft}, "C5")
        self.db.insert("warnings", {"warning_id": wid, "incident_id": incident_id, "title": draft["title"],
                                    "message": f"{draft['message_ar']}\n\n{draft['message_en']}", "radius_m": draft["radius_m"],
                                    "status": "draft", "approval_ref": ref, "decided_by": decided_by, "created_at": K.iso()})
        await self.act("waiting", "await_approval", f"Warning draft ready [{decided_by}]; waiting for human approval ({ref})",
                       incident=inc, decided_by=decided_by)
        return wid

    async def release(self, ap: dict) -> None:
        d = ap["details"]
        inc = self.rt.incident(ap["incident_id"])
        self.db.update("warnings", "warning_id", d["warning_id"], {"status": "released", "released_at": K.iso()})
        await self.act("completed", "warning_released",
                       f"SIMULATED release: one message to all residents within {d['radius_m']} m of {ap['incident_id']} ({ap['approval_ref']})",
                       incident=inc)

    async def all_clear(self, incident_id: str) -> None:
        inc = self.rt.incident(incident_id)
        self.db.execute("UPDATE warnings SET status = 'all_clear', cleared_at = ? WHERE incident_id = ? AND status = 'released'",
                        [K.iso(), incident_id])
        await self.act("completed", "all_clear", f"SIMULATED all-clear message sent to the same residents ({incident_id})", incident=inc)

    async def draft_teaching_summary(self, incident_id: str) -> None:
        inc = self.rt.incident(incident_id)
        acts = [a["summary"] for a in self.db.all("SELECT summary FROM activity WHERE incident_id = ? ORDER BY id LIMIT 25", [incident_id])]
        facts = {"category": inc["category"], "severity": inc["severity"], "plan": (inc.get("plan") or {}).get("actions"),
                 "steps": acts}
        data = await self.llm.ask_json(SUMMARY_PROMPT, json.dumps(facts, ensure_ascii=False))
        if data and isinstance(data.get("summary"), str) and len(data["summary"]) > 20:
            summary, decided_by = data["summary"][:900], "llm"
        else:
            summary, decided_by = (f"A synthetic {inc['category'].replace('_', ' ')} incident (severity {inc['severity']}) was reported and verified. "
                                   f"The coordinator planned: {', '.join((inc.get('plan') or {}).get('actions', [])) or 'monitoring'}. "
                                   "Agents shared routes, resources and warnings through the Integration Hub with human approvals. "
                                   "Lesson: verified information and early coordination reduce response time."), "rules"
        ref = self.rt.create_approval(inc, "teaching_summary", f"Send anonymised learning summary of {incident_id} to Education",
                                      {"summary": summary}, "C5")
        await self.act("waiting", "await_approval", f"Learning summary drafted [{decided_by}]; needs human review before sending ({ref})",
                       incident=inc, decided_by=decided_by)

    async def send_teaching_summary(self, ap: dict) -> None:
        inc = self.rt.incident(ap["incident_id"])
        start = K.parse_time(inc["created_at"])
        end = max(K.now(), start + timedelta(minutes=1))
        payload = {"dataset_id": f"EMR-LEARN-{inc['incident_id']}", "category": inc["category"],
                   "window_start": K.iso(start), "window_end": K.iso(end), "summary": ap["details"]["summary"],
                   "approval_ref": ap["approval_ref"], "source_ref": f"emergency:{inc['incident_id']}", "data_kind": "observed"}
        await self.rt.send_event("C5", "emergency.teaching.summary", payload, incident=inc)
        await self.act("sending", "teaching_summary", "Sent human-approved anonymised summary to Education ED1",
                       incident=inc, counterpart=K.PARTNER_AGENTS["ED1"][1])
