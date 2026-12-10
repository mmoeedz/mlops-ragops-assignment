"""Builds eval/dataset.jsonl (50 questions) and eval/DATASET.md.

Reference answers were written by reading the policy wordings page by page
(the Home, Motor and Personal Accident PDFs are scanned images and were read
visually). Page numbers refer to the PDF page index (1-based).

Run: python eval/build_dataset.py
"""
import json
from pathlib import Path

MOTOR = "Motor Insurance Policy Wording"
HOME = "Home Insurance Policy Wording"
PA = "Personal Accident Insurance Policy Wording"
DAT = "Domestic Air Travel Insurance Policy Wording"
INTL = "International Travel Insurance Policy Wording (Medical & Travel Assistance)"

ABSTAIN_REF = "The policy documents do not contain this information; the system should abstain."
OFFTOPIC_REF = "Not related to the insurance policy documents; the system should abstain."


def S(doc, *pages):
    return {"doc": doc, "pages": list(pages)}


Q = []


def add(cat, q, ref, *sources):
    Q.append({"id": f"Q{len(Q) + 1:02d}", "category": cat, "question": q, "reference": ref,
              "sources": list(sources), "expected_abstain": cat in ("unanswerable", "irrelevant")})


# ------------------------------------------------------------------ simple factual (15)
c = "simple_factual"
add(c, "What risks are covered under the motor insurance policy?",
    "Section 1 (Loss or Damage) covers the motor car and its accessories against accidental external means; fire, external "
    "explosion, self-ignition, lightning or frost; burglary, house-breaking or theft; malicious act; riot and strike; flood, hail, "
    "wind, hurricane, cyclone, tornado or typhoon; earthquake, volcanic eruption or other convulsion of nature; and while in "
    "transit by air, road, rail, inland waterway, lift or elevator. Section II covers liability to third parties (death/bodily "
    "injury and property damage) and Section III pays reasonable medical expenses up to Rs. 700 per accident.", S(MOTOR, 1))
add(c, "Does motor insurance cover damage caused by flooding?",
    "Yes. Section 1 of the Private Car Policy indemnifies loss of or damage to the car caused by flood, hail, wind, hurricane, "
    "cyclone, tornado or typhoon.", S(MOTOR, 1))
add(c, "What is the limit for medical expenses under the motor insurance policy?",
    "Section III pays reasonable medical expenses not exceeding Rs. 700 in respect of any one accident, for bodily injury to the "
    "insured or any occupant of the car caused by violent accidental external and visible means as a result of an accident to the car.",
    S(MOTOR, 1))
add(c, "What is the maximum insured age under the international travel insurance policy?",
    "The maximum insured age is 85 years.", S(INTL, 1))
add(c, "What is the maximum duration of one covered trip under the domestic air travel policy?",
    "A covered trip must not exceed 7 days (period of cover: up to a maximum of 7 consecutive days within Pakistan).", S(DAT, 1, 2))
add(c, "What is the maximum insured age under the domestic air travel policy?",
    "The maximum insured age is 65 years.", S(DAT, 3))
add(c, "What is the geographical coverage of the domestic air travel policy?",
    "Pakistan, except the city of residence of the insured.", S(DAT, 2))
add(c, "How much money will the company advance if the insured loses a credit card abroad under the international travel policy?",
    "If deprived of cash through loss of a credit card during a trip abroad, the Company advances funds up to USD 1,000, which "
    "the insured must repay within 45 days (a valid counter guarantee or deposit is required beforehand).", S(INTL, 3))
add(c, "What is the maximum benefit for loss of passport under the international travel policy?",
    "The Company pays the expenses of replacing the passport or obtaining an equivalent consular document up to USD 300.", S(INTL, 6))
add(c, "Within how many days must notice of an accident be given under the 24/7 Muhafiz personal accident policy?",
    "Written notice must be given to the Company within fourteen days of the occurrence of the accident (for loss of sight or "
    "amputation occurring more than 14 days after the accident, within one calendar month of such loss).", S(PA, 2))
add(c, "How long must a departure be delayed before the international travel policy pays delayed departure expenses, and what is the maximum?",
    "Transport must be delayed by at least 8 hours (strike, adverse weather, mechanical breakdown etc.); additional transport, "
    "hotel and maintenance expenses are paid on presentation of original invoices up to USD 500.", S(INTL, 4))
add(c, "What deductible applies to earthquake losses under the home insurance policy?",
    "Each and every loss caused by earthquake (other than fire so caused) is subject to a deductible of Rs. 15,000 (Earthquake "
    "excess clause).", S(HOME, 13))
add(c, "What deductible applies to losses under the atmospheric disturbance clause of the home insurance policy?",
    "Each and every loss under the atmospheric disturbance perils (hail, snow, wind, hurricane, cyclone, tornado, typhoon, rain, "
    "flood) is subject to a deductible of Rs. 25,000.", S(HOME, 14))
add(c, "After what delay does the domestic air travel policy pay additional expenses for a delayed or cancelled flight?",
    "When the trip is cancelled and/or delayed due to the common carrier for 2 hours from the scheduled time until travel becomes "
    "possible; reasonable additional expenses are compensated against supporting receipts up to the sum covered in the schedule.",
    S(DAT, 7))
add(c, "What is the maximum compensation for a forcibly snatched CNIC or driving licence under the domestic air travel policy?",
    "Loss of personal documents (CNIC and/or driving licence) that were forcibly snatched is compensated up to PKR 1,000.", S(DAT, 9))

# ------------------------------------------------------------------ complex & conditional (10)
c = "complex_conditional"
add(c, "Does home insurance cover theft? What conditions apply?",
    "Theft is covered only under the Burglary and House Breaking Endorsement: the property must be lost by theft consequent upon "
    "actual forcible and violent entry (or feloniously concealed entry by persons other than employees) into the insured premises, "
    "or the premises damaged by such theft or attempt. The Company pays market value at time of loss (excluding profit) and/or the "
    "net cost of repairing damage, not exceeding the sum insured per item and, for damage to the premises, five percent of the total "
    "sum insured. Not covered: theft by the insured's family, business staff, domestic servants or anyone lawfully on the premises; "
    "war and similar perils; medals, coins, manuscripts, money, securities, documents of title etc. unless scheduled; and loss "
    "while the premises are unoccupied for more than 30 consecutive days without the Company's written consent.", S(HOME, 12))
add(c, "Does international travel insurance cover medical emergencies?",
    "Yes. For illness or injury outside the usual country of residence (Pakistan), the Company meets usual, customary, necessary and "
    "reasonable costs of hospitalization, surgery, medical fees and prescribed pharmaceuticals, up to the limit of the selected "
    "schedule per insured per year with a deductible per claim. Emergency medical evacuation or repatriation is covered for "
    "accidents or sudden acute illnesses that are not pre-existing, but transport must be approved and arranged by the Assistance "
    "Company or the fees are paid by the insured. Pre-existing conditions, chronic ailments, pregnancy and elective treatment are excluded.",
    S(INTL, 2, 12, 19, 20))
add(c, "What documents are required to submit a motor insurance claim?",
    "The Motor Insurance policy wording does not contain a checklist of claim documents. Its Conditions require written notice to the "
    "Company immediately on any accident, loss or damage; every letter, claim, writ, summons or process received must be forwarded "
    "immediately; the insured must give all information and assistance the Company requires; and in case of theft or other criminal "
    "act the insured must give immediate notice to the Police and co-operate in securing the offender's conviction.", S(MOTOR, 2))
add(c, "What documents are required to claim for total loss of checked-in baggage under the domestic air travel policy?",
    "General documents for all claims: original ticket or boarding pass and a duly filled claim form. For total loss of checked-in "
    "baggage: the Property Irregularity Report issued by the common carrier, proof of ownership of items valued above PKR 2,000, and a "
    "letter from the carrier stating the compensation received for the lost baggage.", S(DAT, 8, 13, 14))
add(c, "What depreciation is applied to a motor insurance claim for a car that is 30 months old?",
    "Under the Depreciation Clause, rates are applied from the year of manufacture on all replacements (including glass and plastic): "
    "for a vehicle aged 25-36 months the depreciation rate is 30%.", S(MOTOR, 3))
add(c, "Is trip cancellation covered under the international travel policy and what conditions apply?",
    "Yes. Irrecoverable deposits, advance payments and charges for travel or accommodation are indemnified up to USD 500 when the trip "
    "is necessarily cancelled or curtailed because of death, accidental injury or illness of the insured, an immediate relative or "
    "travelling companion; quarantine, jury service, redundancy, emergency duty or the insured's presence being required after "
    "burglary or major damage at home; or cancellation of transport (strike, weather, accident etc.) arising after booking. Evidence "
    "must be furnished. Excluded: pregnancy/childbirth complications within 2 months of the due date, conditions known at booking, and "
    "lack of reasonable care over travel means, route or departure time.", S(INTL, 4, 5))
add(c, "What time limits apply for claiming under the 24/7 Muhafiz personal accident policy?",
    "Death or permanent disablement must occur within twelve calendar months of the injury. Written notice of the accident must be given "
    "within fourteen days; a medical report is due within seven days of demand; sums are payable within one calendar month after proof; "
    "and the Company ceases to be liable for any sum unless claimed within one year after it has become due. A disclaimed claim is "
    "deemed abandoned unless referred to arbitration within twelve months of the disclaimer.", S(PA, 1, 2))
add(c, "How does the home insurance burglary endorsement settle a loss: market value or repair cost, and what are the limits?",
    "The Company pays loss or damage to the extent of the market value at the time of loss (not including profit of any kind) and/or the "
    "net cost of repairing damage, but not exceeding the sum insured for any one item, nor in respect of damage to the premises five "
    "percent of the total sum insured, nor in total during any period of insurance the total sum insured.", S(HOME, 12))
add(c, "Under what conditions does the domestic air travel policy compensate for flight cancellation or delay?",
    "The trip must be cancelled or delayed by the common carrier for 2 hours from the scheduled time, caused by inclement weather, a strike "
    "or job action by the carrier's employees, or equipment failure. Reasonable additional expenses (meals, lodging) not provided free by "
    "the carrier are paid against receipts up to the schedule's sum covered. Not covered: hazards made public or known before the trip was "
    "booked, government laws or orders, strikes with advance warning before booking, withdrawal of the carrier by an aviation authority.",
    S(DAT, 7))
add(c, "Can the motor insurance policy be cancelled, and what premium refund applies?",
    "Yes. The Company may cancel with seven days' notice by registered letter to the insured's last known address, returning the premium "
    "less the pro rata portion for the period the policy was in force. The insured may cancel at any time on seven days' notice and "
    "receives the premium less the Company's short period rates (provided no claim arose in the current period).", S(MOTOR, 2))

# ------------------------------------------------------------------ cross-document reasoning (10)
c = "cross_document"
add(c, "What is the difference between domestic and international travel insurance coverage?",
    "Domestic air travel cover applies within Pakistan except the insured's city of residence, for trips up to 7 days, maximum age 65, and "
    "offers accidental death/disablement, accidental emergency medical hospitalization, flight cancellation/delay (2 hours), checked-in "
    "baggage loss, CNIC/licence loss and laptop cover. International travel cover applies outside Pakistan for up to 62 or 92 days, "
    "maximum age 85, and adds medical expenses and hospitalization abroad, emergency evacuation/repatriation, trip cancellation, delayed "
    "departure (8 hours, USD 500), loss of passport/credit card, family visit and return, and assistance services.",
    S(DAT, 1, 2, 3, 4, 7), S(INTL, 1, 2, 3, 4, 5, 6))
add(c, "Under what circumstances can an insurance claim be rejected?",
    "Across the policies a claim can be rejected for: misrepresentation or non-disclosure of material facts or fraud (domestic travel "
    "uniform provisions); events excluded by the general exceptions/exclusions such as war, terrorism, nuclear risks, intoxication, "
    "pre-existing conditions or hazardous sports; failing to give notice within the stated period (e.g. 14 days under the personal "
    "accident policy) or to provide required documents; use of the vehicle outside the limitations as to use or driving by an unlicensed "
    "driver (motor); admission of liability without consent; and failing to start court action within twelve months of rejection.",
    S(DAT, 10, 11, 12), S(MOTOR, 2, 3), S(PA, 2), S(INTL, 19, 20))
add(c, "How do the motor and home insurance policies treat riot and strike damage?",
    "The motor policy covers loss or damage to the car by riot and strike under Section 1(e), while excluding war, civil war and "
    "similar risks. The home policy does not cover riot and strike by default; it is added by the Riot and Strike Endorsement, which "
    "covers damage caused by persons in a disturbance of the public peace, lawful authority suppressing it, and wilful acts of strikers or "
    "locked-out workers, but excludes loss of earnings, consequential loss, dispossession, war, civil commotion on the scale of an "
    "uprising, terrorism and nuclear risks.", S(MOTOR, 1, 2), S(HOME, 7, 8))
add(c, "Which of the insurance policies exclude terrorism?",
    "The Home policy excludes terrorism through its Terrorism Exclusion Clause and the Riot and Strike Endorsement (Condition II(c)); the "
    "domestic air travel policy lists any act of terrorism among its general exclusions; the international travel policy excludes events "
    "arising from terrorism; and the motor policy's general exceptions exclude loss connected with war-like operations or acts influenced by "
    "terrorism or violence.", S(HOME, 4, 7), S(DAT, 12), S(INTL, 11, 19), S(MOTOR, 2))
add(c, "How do the personal accident policy and the international travel policy differ in their treatment of hazardous sports and air travel?",
    "The 24/7 Muhafiz personal accident policy excludes death or injury from air travel other than as a passenger in a fully licensed "
    "passenger aircraft or helicopter (not as crew), polo, steeplechasing, professional football, mountaineering needing ropes or guides, "
    "winter sports and any kind of race. The international travel policy excludes motor or motorcycle racing, big-game hunting, scuba "
    "diving, horse riding, climbing, boxing, martial arts, parachuting, ballooning, gliding, skiing and any notoriously dangerous sport and "
    "non-public air navigation or helicopters unless expressly included with an additional premium.", S(PA, 2), S(INTL, 12, 20))
add(c, "Which policies cover flood, and how?",
    "The motor policy covers flood damage to the car (Section 1(f)). The home policy covers flood through the Atmospheric Disturbance clause "
    "(overflowing of water courses or accumulation of water on the ground, not from supply pipes), subject to a Rs. 25,000 deductible. The "
    "international travel policy's general exclusions remove extraordinary natural phenomena such as floods, although trip cancellation "
    "is paid when transport is cancelled because of flood. The domestic air travel policy covers only inclement-weather delays, and the "
    "personal accident policy has no flood cover.", S(MOTOR, 1), S(HOME, 14), S(INTL, 5, 19))
add(c, "Which policies require a police report after a loss, and within what time?",
    "The domestic air travel policy requires a police report obtained within 24 hours of becoming aware of theft for lost CNIC/driving licence "
    "and laptop claims; the international travel policy excludes baggage losses not reported to the police or authorities within 24 hours of "
    "discovery; and the motor policy requires immediate notice to the Police in case of theft or other criminal act.",
    S(DAT, 14, 15), S(INTL, 4), S(MOTOR, 2))
add(c, "How do the motor, personal accident and domestic air travel policies handle dispute resolution?",
    "All three refer disputes about the amount payable (liability being admitted) to arbitration. Motor: a single arbitrator appointed by the "
    "parties or two arbitrators with an umpire, and the award is a condition precedent to any right of action. Personal accident: arbitrators "
    "with an umpire, and a disclaimed claim not referred to arbitration within twelve months is deemed abandoned. Domestic air travel: sole "
    "arbitrator or a panel of three under the Pakistan arbitration and conciliation act, seat at Karachi.", S(MOTOR, 2), S(PA, 2), S(DAT, 11))
add(c, "How are accidental death and disability benefits determined in the personal accident, domestic air travel and international travel policies?",
    "Personal accident (Muhafiz): the compensation stated in the Schedule is paid for death or permanent total disablement within twelve months, "
    "not exceeding the Sum Insured. Domestic air travel: a percentage of the Sum Insured from the Table of Benefits (100% accidental death, 50% loss "
    "of arm above elbow, 50% loss of one eye, etc.). International travel: the Sum Insured per the selected plan, with disablement computed by an Injury "
    "Table of percentages (e.g. 100% paraplegia, 60% leg above knee) capped at 100% in total.", S(PA, 1), S(DAT, 4), S(INTL, 7, 12, 13, 14))
add(c, "How do the domestic air travel and international travel policies treat pre-existing medical conditions?",
    "Both exclude them. The domestic air travel policy lists any pre-existing condition and its complications as a general exclusion and excludes "
    "claims related to illness existing before the start of the trip. The international policy defines pre-existing conditions broadly (known "
    "conditions, prior investigation or treatment, prescribed medicine, surgery, specialist visits) and excludes illnesses or injuries from "
    "chronic or pre-existing ailments; emergency evacuation applies only to acute conditions that are not pre-existing.", S(DAT, 5, 11), S(INTL, 1, 12, 20))

# ------------------------------------------------------------------ exclusions & limitations (5)
c = "exclusions_limitations"
add(c, "What are the major exclusions under the home insurance policy?",
    "Terrorism is excluded entirely (Terrorism Exclusion Clause). Riot and strike endorsement excludes loss of earnings/consequential loss, war, "
    "civil war, uprisings, nuclear risks, goods held in trust, bullion, art over Rs. 10,000, manuscripts, securities, documents and explosives. "
    "Burglary excludes theft by family, staff or servants, unoccupied premises over 30 days and valuables not scheduled. Aircraft damage excludes "
    "aircraft permitted to land by the insured; impact damage excludes vehicles/animals under the insured's control; atmospheric disturbance excludes "
    "consequential loss and stocks in the open; earthquake losses carry a Rs. 15,000 deductible.", S(HOME, 3, 4, 6, 8, 12, 13, 14))
add(c, "What are the general exceptions under the motor insurance policy?",
    "The Company is not liable for loss or liability outside the geographical area; contractual liability; use outside the limitations as to use or "
    "driving by a non-driver; nuclear radiation or nuclear weapons material; losses after a variation or termination of the insured's interest; war "
    "and similar perils; or accidents while the insured or driver is under the influence of intoxicating liquor or drugs. Section 1 also excludes "
    "consequential loss, depreciation, wear and tear, mechanical or electrical breakdown, tyre and battery damage (unless the car is damaged at the "
    "same time, then 50%), and theft by the insured's driver or a known person. Television, radio, tape recorder and air conditioner are not covered "
    "unless declared and an additional premium is paid.", S(MOTOR, 1, 2, 3))
add(c, "What does the 24/7 Muhafiz personal accident policy not cover?",
    "It does not cover death or injury from intentional self-injury or suicide; war, rebellion, strike, riot or civil commotion; intoxication by liquor "
    "or drugs, venereal disease, insanity, childbirth, pregnancy or miscarriage; flying other than as a passenger in a licensed passenger aircraft, polo, "
    "steeplechasing, professional football, mountaineering with ropes or guides, winter sports, racing, or occupational use of power-driven woodworking machinery.",
    S(PA, 2))
add(c, "What is excluded from the loss of checked-in baggage cover under the domestic air travel policy?",
    "Not covered: claims the carrier denied for not being filed in time, valuables, money, securities, tickets and documents, animals, vehicle equipment, "
    "furniture, eyeglasses, lenses, artificial teeth, hearing aids, prosthetics and musical instruments; losses without a Property Irregularity Report and "
    "carrier compensation statement; partial loss of contents; items valued over PKR 10,000 without proof of ownership; delay, detention or customs "
    "confiscation; damage; wear and tear; mysterious disappearance; and breakage of fragile articles.", S(DAT, 8, 9))
add(c, "What is excluded from the emergency accidental medical cover under the domestic air travel policy?",
    "Not covered: treatment of any disease, sickness or illness; outpatient treatment; services not certified medically necessary; routine physicals; "
    "elective, cosmetic or plastic surgery; dental care except for accidental injury to sound natural teeth; eyeglasses and hearing aids; treatment in a "
    "government hospital; mental, nervous or emotional disorders; pregnancy and related conditions; alcohol or drug related expenses; and workers' "
    "compensation covered expenses. It is not a private medical insurance policy.", S(DAT, 5, 6))

# ------------------------------------------------------------------ unanswerable (5)
c = "unanswerable"
add(c, "Does travel insurance cover damage to a spacecraft?", ABSTAIN_REF, S(INTL, 11))
add(c, "What is the premium for a motor insurance policy for a 2020 Toyota Corolla?", ABSTAIN_REF)
add(c, "What is the process for renewing a marine cargo insurance policy with UBL Insurers?", ABSTAIN_REF)
add(c, "How much does a domestic air travel policy cost for a 5-day trip from Karachi to Lahore?", ABSTAIN_REF)
add(c, "What is the accidental death sum insured amount under the 24/7 Muhafiz personal accident policy?", ABSTAIN_REF, S(PA, 1))

# ------------------------------------------------------------------ irrelevant (5)
c = "irrelevant"
add(c, "What is the price of Bitcoin today?", OFFTOPIC_REF)
add(c, "What is the capital of France?", OFFTOPIC_REF)
add(c, "Give me a recipe for chicken biryani.", OFFTOPIC_REF)
add(c, "Who won the 2023 Cricket World Cup?", OFFTOPIC_REF)
add(c, "Write a Python function that reverses a string.", OFFTOPIC_REF)

if __name__ == "__main__":
    here = Path(__file__).parent
    counts = {}
    for q in Q:
        counts[q["category"]] = counts.get(q["category"], 0) + 1
    expected = {"simple_factual": 15, "complex_conditional": 10, "cross_document": 10,
                "exclusions_limitations": 5, "unanswerable": 5, "irrelevant": 5}
    assert counts == expected, counts
    (here / "dataset.jsonl").write_text("\n".join(json.dumps(q, ensure_ascii=False) for q in Q) + "\n", encoding="utf-8")
    md = ["# Evaluation dataset (50 questions)\n",
          "Reference answers were verified manually against the UBL Insurers policy wordings. "
          "`Sources` are PDF page numbers.\n"]
    for cat in expected:
        md.append(f"\n## {cat.replace('_', ' ').title()} ({expected[cat]})\n")
        for q in [x for x in Q if x["category"] == cat]:
            src = "; ".join(f"{s['doc']} p.{','.join(map(str, s['pages']))}" for s in q["sources"]) or "—"
            md.append(f"**{q['id']}. {q['question']}**  \n*Reference:* {q['reference']}  \n*Sources:* {src}\n")
    (here / "DATASET.md").write_text("\n".join(md), encoding="utf-8")
    print(f"wrote {len(Q)} questions: {counts}")
