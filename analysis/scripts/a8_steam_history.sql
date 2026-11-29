-- A8 데이터 추출 ② Steam PC 새 상품 가격 이력 (mariadb-re에서, 읽기 전용)
-- ①(a8_rating_games.sql)과 같은 게임만. price_history는 "가격이 바뀐 때"만 쌓여 있다.
-- 스토어 이름이 다르면 비어 나온다: SELECT DISTINCT store FROM price_history; 로 확인.
-- sudo mariadb gamenuri -B --default-character-set=utf8mb4 < a8_steam_history.sql > a8_steam_history.tsv
SELECT p.game_id, p.edition, p.collected_at, p.discount_pct, p.regular_krw
FROM price_history p
JOIN games g USING (game_id)
JOIN game_review_stats s USING (game_id)
WHERE p.store = 'steam'
  AND p.platform = 'PC'
  AND p.item_condition = 'new'
  AND p.variant_name IS NULL                -- 에디션 가격이 아닌 본편 가격
  AND g.parent_game_id IS NULL
  AND g.game_type IN (0, 8, 9, 10)
  AND g.release_date IS NOT NULL
  AND s.positive_pct_all IS NOT NULL
  AND s.review_count_all >= 50
ORDER BY p.game_id, p.collected_at;
