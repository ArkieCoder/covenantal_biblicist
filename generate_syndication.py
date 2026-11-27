#!/usr/bin/env python3
"""Generate feed.xml, sitemap.xml, and robots.txt from published article metadata.

The RSS items carry the article prose as HTML. Article sources are LaTeX, so
the body is converted with pandoc after a small in-memory normalization pass;
footnotes, sidenotes, and citations are omitted. The files under articles/ are
never modified.
"""

import html
import os
import re
import subprocess
import sys
from datetime import datetime, time, timezone
from email.utils import format_datetime
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from generate_index import collect_articles, strip_command
from generate_tags import collect_tags, tag_slug

SCRIPT_DIR = Path(__file__).parent
ARTICLES_DIR = SCRIPT_DIR / "articles"
SITE_URL = os.environ.get("SITE_URL", "https://covenantalbiblicist.unitedentropy.com").rstrip("/")

FEED_TITLE = "Covenantal Biblicist"
FEED_DESCRIPTION = "Theological papers on complementarian ministry and church governance"

# \backslashbox comes from diagbox; defined in the article-local preamble,
# which pandoc never sees.
VIRTUAL_PREAMBLE = "\\newcommand{\\backslashbox}[2]{#1 / #2}\n"

# Pandoc's math parser rejects \\ line breaks in display math, but tabular rows
# need them. Restrict the flattening to math regions only.
MATH_REGIONS = re.compile(
    r'(\$\$.*?\$\$)|((?<!\\)\\\[.*?(?<!\\)\\\])|'
    r'(\\begin\{equation\*?\}.*?\\end\{equation\*?\})',
    re.S,
)


def absolute(path):
    """Turn a site-relative path into an absolute URL."""
    return f"{SITE_URL}/{path.lstrip('/')}"


def rfc822(date_value):
    """Format a metadata date as an RFC 822 timestamp (UTC midnight)."""
    if isinstance(date_value, datetime):
        dt = date_value
    else:
        dt = datetime.combine(date_value, time.min)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return format_datetime(dt)


def iso_date(date_value):
    return date_value.isoformat()[:10]


def plain_text(fragment):
    """Reduce an abstract's HTML to a single line of plain text."""
    text = re.sub(r'<[^>]+>', ' ', fragment or '')
    return re.sub(r'\s+', ' ', html.unescape(text)).strip()


def cdata(text):
    """Wrap text in CDATA, splitting any embedded ]]> sequence."""
    return '<![CDATA[' + text.replace(']]>', ']]]]><![CDATA[>') + ']]>'


def normalize_latex(source):
    """Prepare a main.tex body for pandoc without touching the source file."""
    match = re.search(r'\\begin\{document\}(.*)\\end\{document\}', source, re.S)
    body = match.group(1) if match else source

    # The summary is emitted separately in the feed; don't duplicate it.
    body = re.sub(r'\\begin\{abstract\}.*?\\end\{abstract\}', '', body, flags=re.S)

    # Footnotes, sidenotes, and citations are omitted from the feed entirely;
    # full bibliographic detail stays in the PDF. strip_command() balances braces.
    for command in ('footnote', 'footcite', 'cite', 'scriptref', 'biblever'):
        body = strip_command(body, command)

    # fullwidth + resizebox hides the tabular from pandoc; unwrap it.
    body = re.sub(r'\\begin\{fullwidth\}\\noindent\\resizebox\{\\linewidth\}\{!\}\{%[^\n]*\n', '', body)
    body = re.sub(r'(?m)^\}\s*\n\\end\{fullwidth\}[^\n]*\n', '', body)

    # pandoc's math parser rejects \tag{...} and \\ line breaks in display math.
    # The equation labels are named in the prose, so dropping them loses no sense.
    body = strip_command(body, 'tag')
    body = MATH_REGIONS.sub(lambda m: re.sub(r'\\\\(?:\[[^\]]*\])?', ' ', m.group(0)), body)

    return VIRTUAL_PREAMBLE + '\n' + body


def article_body_html(article):
    """Convert one article's LaTeX body to HTML with pandoc."""
    source = (ARTICLES_DIR / article['dir_name'] / 'main.tex').read_text(encoding='utf-8')
    try:
        result = subprocess.run(
            ['pandoc', '-f', 'latex', '-t', 'html', '--wrap=none'],
            input=normalize_latex(source),
            text=True,
            capture_output=True,
        )
    except FileNotFoundError:
        raise SystemExit("pandoc is required to generate the feed; install it (apt install pandoc in CI)")

    if result.returncode != 0:
        raise SystemExit(f"pandoc failed for {article['dir_name']}:\n{result.stderr}")

    for line in result.stderr.splitlines():
        print(f"pandoc [{article['dir_name']}]: {line}", file=sys.stderr)
    return result.stdout.strip()


def build_feed(articles):
    """Build an RSS 2.0 feed with a summary and full HTML body per article."""
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom"'
        ' xmlns:content="http://purl.org/rss/1.0/modules/content/">',
        '  <channel>',
        f'    <title>{escape(FEED_TITLE)}</title>',
        f'    <link>{escape(absolute(""))}</link>',
        f'    <description>{escape(FEED_DESCRIPTION)}</description>',
        '    <language>en</language>',
        f'    <atom:link href={quoteattr(absolute("feed.xml"))} rel="self" type="application/rss+xml" />',
        f'    <lastBuildDate>{rfc822(datetime.now(timezone.utc))}</lastBuildDate>',
    ]

    for article in articles:
        page_url = absolute(article['url'])
        body = article_body_html(article)
        # The abstract contains HTML entities from extract_abstract(); CDATA
        # does not decode them, so unescape before embedding the markup.
        summary = html.unescape(article.get('abstract', ''))

        content = []
        if summary:
            content.append(f'<div class="feed-summary">{summary}</div>')
        content.append(body)
        content_xml = '\n'.join(content)

        lines.extend([
            '    <item>',
            f'      <title>{escape(str(article["title"]))}</title>',
            f'      <link>{escape(page_url)}</link>',
            f'      <guid isPermaLink="true">{escape(page_url)}</guid>',
            f'      <pubDate>{rfc822(article["date"])}</pubDate>',
            f'      <description>{escape(plain_text(summary))}</description>',
            f'      <content:encoded>{cdata(content_xml)}</content:encoded>',
        ])
        for tag in article.get('tags', []):
            lines.append(f'      <category>{escape(str(tag))}</category>')
        lines.append('    </item>')

    lines.extend(['  </channel>', '</rss>', ''])
    return '\n'.join(lines)


def build_sitemap(articles, tags):
    """Build a sitemap of every HTML page, with stable lastmod dates."""
    all_dates = [article['date'] for article in articles]
    for tagged in tags.values():
        all_dates.extend(item['date'] for item in tagged)
    newest = max(all_dates) if all_dates else None

    paths = ['']
    if newest:
        paths.append('about.html')
    paths.extend(article['url'] for article in articles)
    if newest:
        paths.append('tags/')
        paths.extend(f'tags/{tag_slug(tag)}/' for tag in sorted(tags))

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]
    for path in paths:
        lines.append('  <url>')
        lines.append(f'    <loc>{escape(absolute(path))}</loc>')
        if newest:
            date_value = newest
            if path in (article['url'] for article in articles):
                date_value = next(a['date'] for a in articles if a['url'] == path)
            lines.append(f'    <lastmod>{iso_date(date_value)}</lastmod>')
        lines.append('  </url>')
    lines.extend(['</urlset>', ''])
    return '\n'.join(lines)


def build_robots():
    return '\n'.join([
        'User-agent: *',
        'Allow: /',
        '',
        f'Sitemap: {absolute("sitemap.xml")}',
        '',
    ])


def main(output_dir=None):
    output_dir = Path(output_dir) if output_dir else SCRIPT_DIR
    output_dir.mkdir(parents=True, exist_ok=True)

    articles, _ = collect_articles()
    tags = collect_tags()

    (output_dir / 'feed.xml').write_text(build_feed(articles), encoding='utf-8')
    (output_dir / 'sitemap.xml').write_text(build_sitemap(articles, tags), encoding='utf-8')
    (output_dir / 'robots.txt').write_text(build_robots(), encoding='utf-8')
    print(f"Generated feed.xml, sitemap.xml, robots.txt ({len(articles)} articles, {len(tags)} tags)")


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else None)
