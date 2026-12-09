# punipuni-cli

『妖怪ウォッチ ぷにぷに』のゲームサーバー API をコマンドラインから利用するための、非公式 Python CLI クライアントです。アプリを起動しなくても、ログイン、ステータスの確認、ステージの検索や周回などをターミナルから実行できます。

> 本ツールは非公式の個人制作ツールです。ゲームのアップデートにより動作しなくなる場合があります。利用は自己責任でお願いします。

## できること

- LEVEL5 ID によるログイン（`level5-login`）
- 所持金・人魂などのステータス確認（`status`）
- マップ / ステージの検索（`maps` / `stages`）
- ステージのクリア・周回（`quest`）
- チュートリアルの自動進行（`tutorial-auto`）
- 人魂ショップの確認と購入（`hitodama-shop` / `buy-hitodama`）
- セーブデータの作成・削除（`create-user` / `delete-user`）

## 動作環境

- Python 3.10 以上
- 依存ライブラリ: `requests`, `pycryptodome`（`requirements.txt` に記載）

## セットアップ

```bash
git clone https://github.com/katuneko0/punipuni-cli.git
cd punipuni-cli
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
```

動作確認:

```bash
python3 punipuni_client.py --help
```

## 使い方

### 1. ログイン

初回は LEVEL5 ID でログインします。成功すると認証情報が `auth.json` に保存されます（保存先の既定値は `~/.config/punipuni/auth.json`）。

```bash
python3 punipuni_client.py level5-login --email <LEVEL5 IDのメールアドレス>
```

パスワードは対話形式で入力します（画面には表示されません）。環境変数 `PUNIPUNI_L5_EMAIL` / `PUNIPUNI_L5_PASSWORD` で渡すこともできます。

セーブデータが複数あるアカウントでは、`--player-name` または `--user-id` で対象を指定してください。

手動で認証ファイルを用意する場合は、`auth.example.json` をコピーして各値を入力し、`--auth` でパスを指定します。

```bash
cp auth.example.json auth.json
python3 punipuni_client.py --auth ./auth.json status
```

### 2. よく使うコマンド

```bash
# ステータス（所持金・人魂など）
python3 punipuni_client.py status

# マップ一覧 / ステージ検索
python3 punipuni_client.py maps
python3 punipuni_client.py stages <map_id> --query <検索語>

# ステージをクリアする
python3 punipuni_client.py quest <stage_id>

# 人魂ショップの確認と購入
python3 punipuni_client.py hitodama-shop
python3 punipuni_client.py buy-hitodama <goods_id> --yes
```

共通オプション（`--auth` / `--session` / `--verbose`）はサブコマンドの**前**に置きます。

```bash
python3 punipuni_client.py --verbose status
```

## コマンド一覧

| コマンド | 説明 |
| --- | --- |
| `level5-login` | LEVEL5 ID でログインし `auth.json` を作成 |
| `login` | 保存済みの認証情報でログイン（セッション更新） |
| `init` | 初期化処理を実行 |
| `l5-status` | LEVEL5 ID の連携状態を確認 |
| `web-account` | Web アカウント情報を表示 |
| `status` | 所持金・人魂などのステータスを表示 |
| `get-master` | マスターデータを取得 |
| `map` | 現在のマップ情報を表示 |
| `maps` | マップ一覧を表示 |
| `stages` | ステージ一覧・検索 |
| `missions` | ミッション一覧を表示 |
| `quest` | ステージをクリアする |
| `game-start` / `game-end` / `game-retire` | ゲーム開始 / 終了 / リタイア（低レベル） |
| `tutorials` | チュートリアル状態を表示 |
| `tutorial-set` | チュートリアル状態を設定 |
| `tutorial-auto` | チュートリアルを自動で進める |
| `hitodama-shop` | 人魂ショップの一覧を表示 |
| `buy-hitodama` | 人魂を購入 |
| `create-user` | セーブデータを新規作成 |
| `delete-user` | セーブデータを削除 |

各コマンドの詳しいオプションは `python3 punipuni_client.py <コマンド> --help` で確認できます。

## 注意事項

- `auth.json` にはログインに必要な認証情報が含まれます。**他人と共有したり、公開リポジトリにコミットしたりしないでください**（`.gitignore` で除外済みです）。
- `delete-user` はセーブデータを削除する破壊的な操作です。実行前に必ず対象を確認してください。
- `buy-hitodama` / `create-user` / `delete-user` は、確認のため `--yes` を付けた場合のみ実行します。
