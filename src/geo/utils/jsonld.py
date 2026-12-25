"""文章的结构化数据（schema.org 的 Article）。官网文件和官网发布都用它。"""
from __future__ import annotations

from typing import Any


def article_ld(content: dict[str, Any], brand: str, day: str, url: str = "") -> dict[str, Any]:
    """url 还不知道时不写，由网站补。"""
    org = {"@type": "Organization", "name": brand}
    return {"@context": "https://schema.org", "@type": "Article", "headline": content["title"], "description": content["summary"],
            "datePublished": day, "inLanguage": "zh-CN", "author": org, "publisher": org, **({"url": url, "mainEntityOfPage": url} if url else {})}
