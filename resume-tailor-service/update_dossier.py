import urllib.request
import json

url = "http://127.0.0.1:8420/api/jobs/af319bcfe99c45b79e761f5ee943e1f7?session=Cursor%20research-job"
req = urllib.request.Request(url)
with urllib.request.urlopen(req) as resp:
    dossier = json.loads(resp.read().decode("utf-8"))

for k in ["id", "activities", "revisions", "created_at", "updated_at"]:
    dossier.pop(k, None)

dossier["apply_url"] = "https://jobs.workable.com/view/fomAmsTZKqLrECgi2haMeT/remote-software-engineer-in-united-states-at-multi-media-llc"
dossier["company_context"] = "Multi Media LLC is a global technology company operating a high-traffic live-streaming platform reaching millions of users worldwide. The engineering team tackles complex problems in real-time video, scalability, reliability, and data systems. They value ownership, collaboration, and continuous improvement across autonomous teams."
dossier["why_this_role"] = "Harsh brings direct production experience building an end-to-end video streaming pipeline using FFmpeg HLS transcoding delivered via S3 and CloudFront, reducing seek time from 30s to 1.5s. His work with React and TypeScript on products like CodeExpo aligns directly with the Viewer team needs."
dossier["research_brief"] = """SUMMARY:
- Role: Software Engineer (Viewer team) at Multi Media LLC.
- Fit Score: 9/10. Verdict: Apply. Harsh brings direct production React frontend experience and video streaming pipeline optimization matching the Viewer team.
- Apply or not: Apply. High alignment with high-traffic media platforms and React/TypeScript stack.

APPLY AT:
https://jobs.workable.com/view/fomAmsTZKqLrECgi2haMeT/remote-software-engineer-in-united-states-at-multi-media-llc

GAPS:
- Bachelor\\'s degree expected Dec 2026 rather than fully completed.
- No direct professional mention of Django or Flask specifically, though FastAPI and NestJS experience are present.

WHAT TO PUT IN:
- resume -> resume.pdf as is
- Cover Letter -> Generated cover letter stored on dossier.
- Work Authorization / Sponsorship -> Refer to PERSONAL-ANSWERS.md.

NEEDS HARSH:
- Exact salary expectations and legal authorization details if prompted on Workable.

PEOPLE:
- Multi Media Engineering, Engineering Team, https://www.linkedin.com/company/multimedia-llc"""

put_req = urllib.request.Request(url, data=json.dumps(dossier).encode("utf-8"), headers={"Content-Type": "application/json"}, method="PUT")
with urllib.request.urlopen(put_req) as resp:
    updated = json.loads(resp.read().decode("utf-8"))
print("Successfully updated dossier via PUT. Fit score:", updated.get("fit_score"), "Status:", updated.get("status"), "Cover letter present:", bool(updated.get("cover_letter")))
