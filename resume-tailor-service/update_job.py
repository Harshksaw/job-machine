import json
import urllib.request

url = "http://127.0.0.1:8420/api/jobs/50c58418db944d299c6993d7abf9b8fa?session=Cursor%20research-job"

payload = {
    "discovery_region": None,
    "company": "Hivex",
    "role": "Flutter Developer",
    "job_url": "https://himalayas.app/companies/hivex/jobs/flutter-developer-2970208123",
    "apply_url": "",
    "source": "Himalayas",
    "location": "Worldwide",
    "work_mode": "remote",
    "compensation": "",
    "status": "discovered",
    "priority": "low",
    "fit_score": 4,
    "jd_text": "We are looking for a talented and experienced Flutter Developer to join our creative team and contribute to the development of cutting-edge solutions that align with our commitment to excellence.\nRequirements: \n\nSolid experience in mobile application development using Flutter;\n\n2+ years of commercial experience with Flutter;\n\nDeep knowledge of iOS & Android development;\n\nUpper-intermediate English level (B2+)\n\nGood understanding of OOP, SOLID principles;\n\nExcellent problem-solving and communication skills;\n\nAbility to work both independently and collaboratively in a team environment.\n\nWhat we offer:\n\nRemote job with the freedom to work from anywhere in the world.\n\nFlexible work schedule tailored to your life and work needs.\n\nCompetitive and timely salary.\n\nOpportunities for professional growth and development.\n\nThe chance to gain experience in various fields and participate in exciting projects.\n\nYour ideas and initiatives are always welcome and valued.\n\n\nOriginally posted on Himalayas",
    "company_context": "Hivex is a staffing and recruiting company based in Florida with remote software roles. LinkedIn lists 47 employees, company size 51 to 200, privately held, founded 2020. Sources: https://himalayas.app/companies/hivex/jobs/flutter-developer-2970208123 ; https://linkedin.com/company/hivextech ; https://hivex.tech .",
    "why_this_role": "The role is fully remote and values OOP and problem solving, but the core stack is Flutter with deep iOS and Android, which the bank does not show.",
    "research_brief": "SUMMARY: Remote Flutter developer role requiring 2+ years commercial Flutter, deep iOS and Android knowledge, OOP, SOLID and B2+ English. Fit score 4. Verdict: Retain for review because core Flutter and native mobile stack are absent from the resume bank.\nAPPLY AT: Apply URL is missing (Himalayas job board listing redirects to general board; no direct company careers page confirmed).\nGAPS: No Flutter or Dart experience. No deep native iOS or Android work. OOP/SOLID practices and B2+ English level are unverified in bank.\nWHAT TO PUT IN:\nresume -> resume.pdf as is\nCover Letter -> Highlight production React Native apps serving 2K+ learners and video streaming optimization.\nNEEDS HARSH: None for scoring.\nPEOPLE: None (not eligible at fit 4).",
    "notes": "Tier A. Worldwide remote. Fit 4. No Flutter or Dart in bank. Two React Native apps and backend work are adjacent but not the core stack. Retain for review.",
    "next_action": "Retain for review. Revisit only if Harsh wants to pursue a Flutter role.",
    "deadline": "",
    "fit_analysis": {
      "score": 4,
      "recommendation": "review",
      "verdict": "Keep Hivex in review because Harsh Saw has shipped production mobile apps and lacks documented evidence for the commercial Flutter and native platform requirements.",
      "role_thesis": "Harsh Saw has shipped two production React Native apps serving 2K+ learners and built the video pipeline that brought seek time from 30s to 1.5s.",
      "keywords": [
        "mobile application development using Flutter",
        "2+ years of commercial experience with Flutter",
        "Deep knowledge of iOS & Android development",
        "Upper-intermediate English level (B2+)",
        "OOP, SOLID principles",
        "problem-solving and communication skills",
        "work both independently and collaboratively"
      ],
      "evidence": [
        {
          "requirement": "Solid experience in mobile application development using Flutter",
          "strength": "partial",
          "proof": "Shipped two production React Native apps serving 2K+ learners. This demonstrates production mobile delivery.",
          "source_ids": ["jythu.bullet.1"]
        },
        {
          "requirement": "2+ years of commercial experience with Flutter",
          "strength": "gap",
          "proof": "The ledger documents no commercial Flutter work.",
          "source_ids": []
        },
        {
          "requirement": "Deep knowledge of iOS & Android development",
          "strength": "gap",
          "proof": "The ledger does not document native iOS or Android development.",
          "source_ids": []
        },
        {
          "requirement": "Upper-intermediate English level (B2+)",
          "strength": "gap",
          "proof": "The ledger does not establish a B2+ English level.",
          "source_ids": []
        },
        {
          "requirement": "Good understanding of OOP, SOLID principles",
          "strength": "partial",
          "proof": "The typed IPC bridge for a desktop uploader exposed 70+ gRPC service methods to the renderer. This gives a concrete interface design example, with specific OOP and SOLID practices unverified.",
          "source_ids": ["ommuse.bullet.3"]
        },
        {
          "requirement": "Problem-solving skills",
          "strength": "strong",
          "proof": "Built a video streaming pipeline that reduced seek time from 30s to 1.5s and cut bandwidth by approximately 70%.",
          "source_ids": ["jythu.bullet.2"]
        },
        {
          "requirement": "Communication skills",
          "strength": "partial",
          "proof": "Owns engineering support for enterprise customers and monitors usage to identify needs. The ledger gives no specific communication example.",
          "source_ids": ["ommuse.bullet.5"]
        },
        {
          "requirement": "Ability to work both independently and collaboratively in a team environment",
          "strength": "partial",
          "proof": "Built and deployed an internal LMS migration platform as sole developer for 1,500+ staff and instructors, and helped replace HubSpot with in-house product analytics at OmMuse. The ledger gives limited detail on how the team worked together.",
          "source_ids": ["achievement.lms", "ommuse.bullet.2"]
        }
      ],
      "gaps": [
        "No documented Flutter development or 2+ years of commercial Flutter experience.",
        "No documented depth in native iOS and Android development.",
        "OOP and SOLID practices and the requested B2+ English level are unverified."
      ],
      "positioning": [
        "Keep the opportunity active for review. Confirm the opening is still listed before reconsidering it. The supplied Himalayas listing redirects to the general job board.",
        "Lead with the two production React Native apps and the video seek time improvement. Use the desktop uploader bridge if asked for an interface design example.",
        "State the commercial Flutter and native platform gaps up front and revisit the fit if Hivex accepts transferable mobile experience."
      ]
    },
    "cover_letter": "Hivex's Flutter Developer posting caught my eye because it pairs a remote setup with hands on mobile work. I'm interested in the engineering problems behind the app, especially what happens when people need to sign in, watch a lesson, and get back to the part they were looking for.\n\nAt Jythu Ltd, I shipped two production React Native apps for a learning platform serving 2K+ learners. I also built the video delivery pipeline. It brought seek time down from 30s to 1.5s and cut bandwidth by approximately 70%.\n\nMy production mobile work is in React Native. I can't document the commercial Flutter experience or the depth in iOS and Android that the posting asks for. If there's room to consider that background, I'd be glad to walk through the apps and the video work.",
    "application_answers": [],
    "tailored_resume_id": None,
    "form_fields": [],
    "review": None
}

req = urllib.request.Request(
    url,
    data=json.dumps(payload).encode("utf-8"),
    headers={"Content-Type": "application/json"},
    method="PUT"
)

try:
    with urllib.request.urlopen(req) as response:
        print("Status code:", response.status)
        print("Response:", response.read().decode("utf-8"))
except Exception as e:
    print("Error:", e)
