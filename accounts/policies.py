"""The documents people accept at sign-up, by version (D25). A new version is a new date; people
accept it at their next sign-in before using the console. Organisations' owners are emailed at least
NOTICE_DAYS before a new version takes effect (terms of service, "Changes"), with what it changes:
python -m accounts.operator --operator <you> terms-notice VERSION --effective DATE --reason R."""

from datetime import UTC, date, datetime

# The version people have accepted, and the one that takes its place on TAKES_EFFECT (UTC). Until that day the
# website shows the new one beside it (/terms/next), so owners can read it when they are told of it: the notice
# goes out NOTICE_DAYS before, and the day set here must be the day the notice names. web/src/policy-dates.ts
# says the same. Once it is in force, IN_FORCE becomes it when the next one is written.
IN_FORCE = "2026-12-06"
NEW = "2026-12-31"
TAKES_EFFECT = date(2027, 2, 8)
PATHS = {"terms": "/terms", "acceptable_use": "/acceptable-use", "privacy": "/privacy"}
NOTICE_DAYS = 30


def today() -> date:
    return datetime.now(UTC).date()


def new_in_force() -> bool:
    return today() >= TAKES_EFFECT


def current() -> dict[str, str]:
    """The version of each document in force today: what people are asked to accept."""
    return dict.fromkeys(PATHS, NEW if new_in_force() else IN_FORCE)


def coming() -> dict | None:
    """The published version not yet in force, and when it will be."""
    if new_in_force():
        return None
    return {
        "version": NEW,
        "takes_effect": TAKES_EFFECT.isoformat(),
        "paths": {document: f"{path}/next" for document, path in PATHS.items()},
    }


# The terms added for an organisation that buys a plan (/plan-terms): agreed to with the price, before paying, and
# recorded with it (accounts.billing). Nobody else accepts them, so they are not in current().
# They rest on the terms of service NEW, so nobody can buy a plan before those are in force.
PLAN_TERMS = "2026-12-31"

# What a buyer confirms beside the price, as the console shows it and as the agreement records it.
BUYER_STATEMENT = (
    "I'm buying this for my business, profession or organisation, and I have authority to do so. I have read the"
    " terms, including the limits on liability."
)

# What each version changes, as the owner approved it, for the notice emailed to owners.
CHANGES = {
    "2026-12-31": (
        "- Privacy notice: Ask, a research assistant for people with an account, uses OpenAI's models. When you ask"
        " something, your question, the last few messages of that conversation and passages from published laws are"
        " sent to OpenAI to find the law and write the answer; we don't add your name, email address or organisation."
        " We don't keep your questions or the answers. OpenAI doesn't use them to train its models unless a"
        " customer opts in, which we have not, and keeps records to detect abuse for up to 30 days, or longer if the"
        " law requires it. We keep how many messages each person had answered each day and what they cost us, for two"
        " years, to apply your plan's monthly AI usage.\n"
        "- Privacy notice: when you pay for a plan online, Stripe is the merchant of record, through its company Link,"
        " and uses your payment and billing details under its own privacy policy. We never see or store card numbers.\n"
        "- Privacy notice: the copy of your data you can download includes the names and filters of your monitors, and"
        " an owner's copy includes the organisation's shared ones. The notice used to say monitors were left out of"
        " downloads. We keep each agreement to buy a plan while the plan runs and for six years after.\n"
        "- Terms of service: they now cover Ask. We make no promise that a text, a legal status or an AI answer is"
        " right, and to the extent the law allows we are not liable for loss from relying on one: check the official"
        " text and take advice from a qualified lawyer before you act. If a court decides we are liable despite this,"
        " the most you can claim is what you paid for the plan for the month or year in which the problem happened.\n"
        "- Terms of service: you cover claims others bring against us because of your use; claims are against Ruhu,"
        " Inc. only, not its people; disputes no longer go to mediation first, and to the extent the law allows"
        " claims are brought one by one, without a jury.\n"
        "- Terms of service: Starter is free, and nobody is charged without agreeing to a plan and its price. Paid"
        " plans are for business and professional use and have short terms of their own, which you see with the price.\n"
        "- The acceptable use policy itself has not changed."
    ),
    "2026-12-06": (
        "- Privacy notice: readers of the website can report a problem with a record. We keep the reason they"
        " pick and, if they chose a part of the text, the words and where they are; the words must come from"
        " the law's text, so a report can't carry anything typed. If they choose the law that changed a record,"
        " we keep which record. To limit how many reports one network can send, its address goes through a"
        " one-way calculation that changes every day, kept until the next day and then deleted. Reports are"
        " deleted 90 days after a reviewer closes them.\n"
        "- Privacy notice: the website's daily totals also count how often a citation is copied.\n"
        "- Privacy notice: a developer account may say what best describes the person and the country they"
        " mainly work in. Both are optional, reported only as totals, never by name, and deleted with the"
        " account.\n"
        "- The terms of service and the acceptable use policy themselves have not changed."
    ),
    "2026-11-30": (
        "- Privacy notice: on a computer that cannot run Gemini Nano, Law check's example questions can be"
        " answered by Gemini in Google's cloud through Open Alvary's free Firebase project, if the visitor"
        " chooses that for an example. Only the example question and the published law it quotes are sent,"
        " under Google's free-service terms, which let Google use them to improve its products. Google's"
        " reCAPTCHA checks such requests come from the page. Not offered in the European Economic Area,"
        " the United Kingdom or Switzerland; the country is read for that decision and not stored. Typed"
        " questions are never sent this way.\n"
        "- The terms of service and the acceptable use policy themselves have not changed."
    ),
    "2026-11-29": (
        "- Privacy notice: Law check's Ask AI can now answer with Gemini Nano, a model in the reader's own"
        " Chrome on a desktop computer; the question is then sent to no AI provider. With any model, Ask AI"
        " sends Open Alvary the question's words or search words drawn from them, and each quotation with its"
        " citation, only to answer that search or check; none of it is logged or stored. To limit abuse,"
        " Law check logs each call's tool, outcome, size and duration with a code for the caller's network"
        " that changes every day, kept for 30 days and never holding the words sent.\n"
        "- Acceptable use policy: Law check's tools are listed without a count, since quote checking now also"
        " takes a few quotes at once.\n"
        "- The terms of service themselves have not changed."
    ),
    "2026-11-22": (
        "- Terms of service: added a clause for Law check receipts explaining what a signed receipt"
        " describes (a published text and what Open Alvary's record lists on a date, with no warranty and"
        " not legal advice) and asking holders to stop showing a receipt's text once a re-check finds no"
        " published text.\n"
        "- Acceptable use policy: stated that Law check at open.alvary.ai/agents/ is Open Alvary's own"
        " service offering five read-only tools without a key for approved records, outside the rule"
        " against third-party apps passing on API or MCP access.\n"
        "- Privacy notice: explained that on Law check, any AI provider key stays in the visitor's"
        " browser, verified receipts stay in the browser tab, and quote checks send the citation, quote"
        " and optional reading only to answer the check and are neither logged nor stored."
    ),
    "2026-11-03": (
        "- We set no cookies on the website and use no advertising. We count how the website is used as daily"
        " totals: pages opened, searches and whether they found anything, records opened and files downloaded,"
        " by country, type of device and the website a visitor came from. These totals hold no address, no"
        " searched words and nothing else about any one visit.\n"
        "- To estimate how many different people visit each day, we pass your network address and type of"
        " browser through a one-way calculation with a code that changes every day. We don't keep the result"
        " or the address, and we delete the code the next day, leaving only the day's number.\n"
        "- The acceptable use policy now says that we count that a search happened and whether it found"
        " anything, never its words.\n"
        "- Counting began when we published this in the privacy notice, on 2 November 2026. The terms of"
        " service themselves have not changed."
    ),
    "2026-11-02": (
        "- We count how the website is used as daily totals: pages opened, searches and whether they found"
        " anything, records opened and files downloaded, by country, type of device and the website a visitor"
        " came from. These totals hold no address, no searched words and nothing else about any one visit."
        " We keep them, since they hold nothing about any one person.\n"
        "- The terms of service themselves have not changed."
    ),
    "2026-10-27": (
        "- Open Alvary is not the publisher of the laws, regulations and judgments in the corpus: the bodies"
        " that issue them publish them. Open Alvary makes copies of the official texts available, each"
        " checked against the official copy, and every record links to the official copy at its publisher,"
        " which prevails where a copy differs."
    ),
    "2026-10-22": (
        "- You may show your users the records and texts your organisation is entitled to, in apps you"
        " offer, within each record's rights and attribution. Don't give them your keys or resell the API"
        " or MCP itself.\n"
        "- What you send the API and MCP is used only to answer it. We don't keep it or share it, and we"
        " don't use it to train anything. Send only what a search needs, and leave out details that"
        " identify a client.\n"
        "- We lower a plan's limits only with 30 days' notice by email.\n"
        "- We email organisation owners at least 30 days before new terms take effect. Using keys or"
        " connected apps after that counts as accepting them.\n"
        "- We suspend the narrowest thing that deals with a problem, a key or a connection before a whole"
        " organisation, and tell you first unless the risk is urgent."
    ),
}
