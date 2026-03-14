# X (Twitter) API MCP Server

X (旧Twitter) の投稿を取得・分析するための MCP (Model Context Protocol) サーバーです。

## 機能

| ツール | 説明 |
|--------|------|
| `search_tweets` | キーワード・ハッシュタグで投稿を検索 |
| `get_user_tweets` | 特定ユーザーの直近の投稿を取得 |
| `get_tweet_thread` | 投稿のスレッド（返信チェーン）を取得 |

## セットアップ

### 1. X API の Bearer Token を取得

[X Developer Portal](https://developer.x.com/) でアプリを作成し、Bearer Token を取得してください。

### 2. 環境変数を設定

```bash
cp .env.example .env
# .env を編集して X_BEARER_TOKEN を設定
```

### 3. Docker で起動

```bash
docker compose build
```

## MCP クライアント設定

### Claude Desktop (`claude_desktop_config.json`)

```json
{
  "mcpServers": {
    "x-api": {
      "command": "docker",
      "args": [
        "run", "-i", "--rm",
        "--env-file", "/path/to/x-api-mcp-server/.env",
        "x-api-mcp-server-x-api-mcp"
      ]
    }
  }
}
```

### Claude Code (`.mcp.json`)

```json
{
  "mcpServers": {
    "x-api": {
      "command": "docker",
      "args": [
        "run", "-i", "--rm",
        "--env-file", "/path/to/x-api-mcp-server/.env",
        "x-api-mcp-server-x-api-mcp"
      ]
    }
  }
}
```

## ツール詳細

### search_tweets

```
query: "生成AI lang:ja"   # 検索クエリ
max_results: 10            # 取得件数 (10〜100)
start_time: "2025-01-01T00:00:00Z"  # 開始日時 (省略可)
```

### get_user_tweets

```
username: "elonmusk"  # @なしのユーザー名
max_results: 10       # 取得件数 (5〜100)
```

### get_tweet_thread

```
tweet_id: "1234567890"  # 投稿ID
```

## 特徴

- **キャッシュ機能**: 同一クエリは TTL (デフォルト5分) 内はキャッシュから返却し、API呼び出しを節約
- **レート制限対応**: 429エラー時に待機時間を明示的に返却
- **データクリーニング**: URL除去・空白正規化でトークン消費を抑制
- **LLM最適化出力**: 必要最小限のフィールドのみ返却する構造化JSON

## X API プランについて

| プラン | 月額 | 検索API |
|--------|------|---------|
| Free | $0 | 利用不可 |
| Basic | $100 | 制限あり |
| Pro | $5,000 | フルアクセス |

`search_tweets` には Basic 以上のプランが必要です。
