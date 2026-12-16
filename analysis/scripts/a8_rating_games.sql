-- A8 데이터 추출 ① 게임 목록·평가 (mariadb-re에서, 읽기 전용)
-- 본편 게임 중 Steam 리뷰가 50개 이상인 게임. 긍정률은 전체 언어 기준(positive_pct_all).
-- sudo mariadb gamenuri -B --default-character-set=utf8mb4 < a8_rating_games.sql > a8_rating_games.tsv
SELECT g.game_id, g.release_date, s.positive_pct_all, s.review_count_all
FROM games g
JOIN game_review_stats s USING (game_id)
WHERE g.parent_game_id IS NULL
  AND g.game_type IN (0, 8, 9, 10)          -- 본편·리메이크·리마스터·확장 본편 (A2와 같은 기준)
  AND g.release_date IS NOT NULL
  AND s.positive_pct_all IS NOT NULL
  AND s.review_count_all >= 50              -- 리뷰가 적으면 긍정률이 잘 흔들린다
ORDER BY g.game_id;
