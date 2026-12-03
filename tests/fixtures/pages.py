"""Synthetic t.me page fixtures modelled on the public markup (class names as served on 2026-12-03)."""

USER_PAGE = """<html><head><meta property="og:title" content="Fixture Person">
<meta property="og:image" content="https://cdn.example.org/fixture.jpg"></head><body>
<div class="tgme_page_photo"><img class="tgme_page_photo_image" src="https://cdn.example.org/fixture.jpg"></div>
<div class="tgme_page_title"><span dir="auto">Fixture Person</span></div>
<div class="tgme_page_extra">@fixture_user</div>
<div class="tgme_page_description">Synthetic bio line one<br/>see https://site.example.com</div>
</body></html>"""

CHANNEL_PAGE = """<html><body>
<div class="tgme_page_title"><span dir="auto">Fixture Channel</span></div>
<div class="tgme_page_extra">12 345 subscribers</div>
<div class="tgme_page_description">Run by @fixture_user for fixtures</div>
<a class="tgme_action_button_new" href="/s/fixture_channel">Preview channel</a>
</body></html>"""

GROUP_PAGE = """<html><body>
<div class="tgme_page_title"><span dir="auto">Fixture Group</span></div>
<div class="tgme_page_extra">1 024 members, 12 online</div>
</body></html>"""

MISSING_PAGE = """<html><head><title>Telegram: Contact @nobody_here</title>
<meta name="robots" content="noindex, nofollow"></head><body>
<div class="tgme_page_extra"></div></body></html>"""


def post(channel: str, pid: int, text: str, date: str, views: str = "1.2K", media: str = "") -> str:
    return (
        f'<div class="tgme_widget_message_wrap js-widget_message_wrap"><div class="tgme_widget_message" '
        f'data-post="{channel}/{pid}">{media}<div class="tgme_widget_message_text js-message_text" dir="auto">'
        f'{text}</div><div class="tgme_widget_message_footer"><span class="tgme_widget_message_views">{views}'
        f'</span><a class="tgme_widget_message_date" href="https://t.me/{channel}/{pid}"><time datetime="{date}" '
        f'class="time">10:00</time></a></div></div></div>'
    )


def channel_preview(channel: str, posts: list[str], before: int | None = None) -> str:
    prev = f'<link rel="prev" href="/s/{channel}?before={before}">' if before else ""
    return (
        f'<html><head>{prev}</head><body><div class="tgme_channel_info_header_title"><span>Fixture Channel</span>'
        f'</div><div class="tgme_channel_info_description">Fixture description</div>'
        f'<span class="counter_value">12.3K</span> <span class="counter_type">subscribers</span>'
        + "".join(posts)
        + "</body></html>"
    )
