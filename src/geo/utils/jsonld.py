"""文章的结构化数据（schema.org 的 Article）。官网文件和官网发布都用它。"""
from __future__ import annotations

from typing import Any


def article_ld(content: dict[str, Any], brand: str, day: str, url: str = "") -> dict[str, Any]:
    """url 还不知道时不写，由网站补。"""
    org = {"@type": "Organization", "name": brand}
    return {"@context": "https://schema.org", "@type": "Article", "headline": content["title"], "description": content["summary"],
            "datePublished": day, "inLanguage": "zh-CN", "author": org, "publisher": org, **({"url": url, "mainEntityOfPage": url} if url else {})}


def hub_ld(content: dict[str, Any], brand: str, day: str) -> dict[str, Any]:
    """专题页：一组文章的目录。"""
    return {"@context": "https://schema.org", "@type": "CollectionPage", "name": content["title"], "description": content["summary"], "dateModified": day,
            "inLanguage": "zh-CN", "publisher": {"@type": "Organization", "name": brand},
            "hasPart": [{"@type": "Article", "headline": x["title"], "url": x["url"]} for x in content["items"]]}
