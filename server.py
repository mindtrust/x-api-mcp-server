"""
X (Twitter) API MCP Server

X APIを通じて投稿データを取得し、LLMが分析・要約・傾向把握できるようにする
MCPサーバーです。
"""

import os
import re
import time
import logging
from datetime import datetime, timezone
from typing import Any

import tweepy
from cachetools import TTLCache
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

load_dotenv()

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("x-api-mcp")

# --- Configuration ---
BEARER_TOKEN = os.getenv("X_BEARER_TOKEN", "")
CACHE_TTL = int(os.getenv("CACHE_TTL", "300"))

if not BEARER_TOKEN:
    logger.warning(
        "X_BEARER_TOKEN is not set. API calls will fail. "
        "Set it in .env or as an environment variable."
    )

# --- Tweepy Client ---
client = tweepy.Client(
    bearer_token=BEARER_TOKEN,
    wait_on_rate_limit=False,
)

# --- Cache ---
_cache: TTLCache = TTLCache(maxsize=256, ttl=CACHE_TTL)

# --- MCP Server ---
mcp = FastMCP(
    "x-api-mcp-server",
    description="X (Twitter) の投稿を検索・取得・分析するためのMCPサーバー",
)

# --- Helpers ---

TWEET_FIELDS = [
    "id",
    "text",
    "created_at",
    "author_id",
    "public_metrics",
    "conversation_id",
    "in_reply_to_user_id",
    "lang",
]
USER_FIELDS = ["id", "username", "name", "public_metrics"]
EXPANSIONS = ["author_id"]


def _clean_text(text: str) -> str:
    """URLや余分な空白を除去してトークン消費を抑える。"""
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _format_tweet(tweet: tweepy.Tweet, users_map: dict[str, Any]) -> dict:
    """ツイートオブジェクトをLLM向けの軽量な辞書に変換する。"""
    metrics = tweet.public_metrics or {}
    author = users_map.get(str(tweet.author_id), {})
    return {
        "id": str(tweet.id),
        "text": _clean_text(tweet.text),
        "created_at": tweet.created_at.isoformat() if tweet.created_at else None,
        "author": {
            "id": str(tweet.author_id),
            "username": author.get("username", "unknown"),
            "name": author.get("name", ""),
        },
        "metrics": {
            "likes": metrics.get("like_count", 0),
            "retweets": metrics.get("retweet_count", 0),
            "replies": metrics.get("reply_count", 0),
            "quotes": metrics.get("quote_count", 0),
        },
        "lang": getattr(tweet, "lang", None),
    }


def _build_users_map(includes: dict | None) -> dict[str, Any]:
    """API応答のincludesからユーザーIDをキーにした辞書を構築する。"""
    if not includes or "users" not in includes:
        return {}
    return {
        str(u.id): {"username": u.username, "name": u.name}
        for u in includes["users"]
    }


def _handle_rate_limit(err: tweepy.TooManyRequests) -> dict:
    """レート制限エラーを分かりやすいメッセージに変換する。"""
    reset_time = None
    if hasattr(err, "response") and err.response is not None:
        reset_epoch = err.response.headers.get("x-rate-limit-reset")
        if reset_epoch:
            reset_time = datetime.fromtimestamp(
                int(reset_epoch), tz=timezone.utc
            ).isoformat()
            wait_seconds = max(0, int(reset_epoch) - int(time.time()))
    else:
        wait_seconds = 900  # default 15 min window

    return {
        "error": "rate_limit_exceeded",
        "message": (
            f"X APIのレート制限に達しました。"
            f"約{wait_seconds}秒後に再試行してください。"
        ),
        "retry_after_seconds": wait_seconds,
        "reset_at": reset_time,
    }


# --- Tools ---


@mcp.tool()
def search_tweets(
    query: str,
    max_results: int = 10,
    start_time: str | None = None,
) -> dict:
    """
    キーワードやハッシュタグでX (Twitter) の投稿を検索します。

    Args:
        query: 検索クエリ（例: "生成AI lang:ja", "#AI"）
        max_results: 取得件数（10〜100、デフォルト10）
        start_time: 取得開始日時（ISO 8601形式、例: "2025-01-01T00:00:00Z"）

    Returns:
        検索結果の投稿リスト（本文、投稿日、ユーザー情報、エンゲージメント数）
    """
    max_results = max(10, min(100, max_results))

    cache_key = f"search:{query}:{max_results}:{start_time}"
    if cache_key in _cache:
        logger.info("Cache hit: %s", cache_key)
        return _cache[cache_key]

    try:
        kwargs: dict[str, Any] = {
            "query": query,
            "max_results": max_results,
            "tweet_fields": TWEET_FIELDS,
            "user_fields": USER_FIELDS,
            "expansions": EXPANSIONS,
        }
        if start_time:
            kwargs["start_time"] = start_time

        response = client.search_recent_tweets(**kwargs)

        if not response.data:
            result = {"tweets": [], "count": 0, "query": query}
            _cache[cache_key] = result
            return result

        users_map = _build_users_map(
            response.includes if hasattr(response, "includes") else None
        )
        tweets = [_format_tweet(t, users_map) for t in response.data]

        result = {
            "tweets": tweets,
            "count": len(tweets),
            "query": query,
        }
        _cache[cache_key] = result
        return result

    except tweepy.TooManyRequests as e:
        return _handle_rate_limit(e)
    except tweepy.TwitterServerError as e:
        return {"error": "server_error", "message": f"X APIサーバーエラー: {e}"}
    except Exception as e:
        return {"error": "unknown_error", "message": str(e)}


@mcp.tool()
def get_user_tweets(
    username: str,
    max_results: int = 10,
) -> dict:
    """
    指定したユーザーの直近の投稿を取得します。

    Args:
        username: Xのユーザー名（@なし、例: "elonmusk"）
        max_results: 取得件数（5〜100、デフォルト10）

    Returns:
        ユーザーの直近の投稿リスト
    """
    max_results = max(5, min(100, max_results))

    cache_key = f"user_tweets:{username}:{max_results}"
    if cache_key in _cache:
        logger.info("Cache hit: %s", cache_key)
        return _cache[cache_key]

    try:
        # ユーザーIDを取得
        user_response = client.get_user(
            username=username, user_fields=USER_FIELDS
        )
        if not user_response.data:
            return {"error": "user_not_found", "message": f"ユーザー @{username} が見つかりません。"}

        user = user_response.data
        user_info = {
            "id": str(user.id),
            "username": user.username,
            "name": user.name,
            "metrics": user.public_metrics,
        }

        # ユーザーのツイートを取得
        tweets_response = client.get_users_tweets(
            id=user.id,
            max_results=max_results,
            tweet_fields=TWEET_FIELDS,
            user_fields=USER_FIELDS,
            expansions=EXPANSIONS,
        )

        if not tweets_response.data:
            result = {"user": user_info, "tweets": [], "count": 0}
            _cache[cache_key] = result
            return result

        users_map = _build_users_map(
            tweets_response.includes
            if hasattr(tweets_response, "includes")
            else None
        )
        # ユーザー自身の情報をマップに追加
        users_map[str(user.id)] = {
            "username": user.username,
            "name": user.name,
        }

        tweets = [_format_tweet(t, users_map) for t in tweets_response.data]

        result = {
            "user": user_info,
            "tweets": tweets,
            "count": len(tweets),
        }
        _cache[cache_key] = result
        return result

    except tweepy.TooManyRequests as e:
        return _handle_rate_limit(e)
    except tweepy.TwitterServerError as e:
        return {"error": "server_error", "message": f"X APIサーバーエラー: {e}"}
    except Exception as e:
        return {"error": "unknown_error", "message": str(e)}


@mcp.tool()
def get_tweet_thread(tweet_id: str) -> dict:
    """
    特定の投稿とそのスレッド（返信チェーン）を取得します。

    Args:
        tweet_id: 取得したい投稿のID

    Returns:
        元の投稿と関連する返信のリスト
    """
    cache_key = f"thread:{tweet_id}"
    if cache_key in _cache:
        logger.info("Cache hit: %s", cache_key)
        return _cache[cache_key]

    try:
        # 元のツイートを取得
        tweet_response = client.get_tweet(
            id=tweet_id,
            tweet_fields=TWEET_FIELDS,
            user_fields=USER_FIELDS,
            expansions=EXPANSIONS,
        )

        if not tweet_response.data:
            return {
                "error": "tweet_not_found",
                "message": f"投稿 ID {tweet_id} が見つかりません。",
            }

        original_tweet = tweet_response.data
        users_map = _build_users_map(
            tweet_response.includes
            if hasattr(tweet_response, "includes")
            else None
        )

        # conversation_id を使ってスレッドの返信を検索
        conversation_id = getattr(original_tweet, "conversation_id", tweet_id)
        replies_response = client.search_recent_tweets(
            query=f"conversation_id:{conversation_id}",
            max_results=50,
            tweet_fields=TWEET_FIELDS,
            user_fields=USER_FIELDS,
            expansions=EXPANSIONS,
        )

        replies = []
        if replies_response.data:
            replies_users = _build_users_map(
                replies_response.includes
                if hasattr(replies_response, "includes")
                else None
            )
            users_map.update(replies_users)
            replies = [
                _format_tweet(t, users_map)
                for t in replies_response.data
                if str(t.id) != str(tweet_id)
            ]

        result = {
            "original_tweet": _format_tweet(original_tweet, users_map),
            "replies": replies,
            "reply_count": len(replies),
            "conversation_id": str(conversation_id),
        }
        _cache[cache_key] = result
        return result

    except tweepy.TooManyRequests as e:
        return _handle_rate_limit(e)
    except tweepy.TwitterServerError as e:
        return {"error": "server_error", "message": f"X APIサーバーエラー: {e}"}
    except Exception as e:
        return {"error": "unknown_error", "message": str(e)}


# --- Entry Point ---

if __name__ == "__main__":
    mcp.run(transport="stdio")
