# ドキュメント一覧

最初は[プロジェクト概要](../README.md)を参照してください。

| 目的 | 資料 |
| --- | --- |
| 開発を始める、他の島に展開する | [開発ガイド](development.md) |
| スコアや類似実績の条件を確認する | [計算・表示仕様](forecast_spec.md)、[風条件による実績選定](strict_wind_history.md) |
| 過去の予測と結果を閲覧する | [公開履歴と管理者の全期間閲覧](history_page.md) |
| 予測を評価する | [予測値の外部評価](evaluation.md) |
| データ収集や障害対応をする | [運用手順](operations.md)、[収集結果の整合性](collection_outcomes.md)、[セキュリティ方針](../SECURITY.md) |
| Webや依存関係の構成を知る | [アーキテクチャ](architecture.md)、[ローカルWeb・静的生成](web.md)、[画像素材の出典](assets.md) |
| 過去の判断を調べる | [検証・設計メモのアーカイブ](archive/README.md)。現行仕様ではありません。 |

しきい値・係数の正本は[`app_config.py`](../flight_forecast/app_config.py)と[`history_selection.py`](../flight_forecast/history_selection.py)、更新・収集時刻の正本は[GitHub Actionsの定義](../.github/workflows/)です。
