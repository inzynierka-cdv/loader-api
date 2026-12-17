-- A portal page sometimes lists the institution's HTML article instead of the files.
-- Keep the listing URL as the call's page. Follow one hop from a document section,
-- never a generic "Links" section, and never recurse from the institution's article.
CREATE VIEW silver.v_intermediate_page AS
WITH links AS (
    SELECT DISTINCT d.url AS page_url, d.doc_url AS article_url, u.offer_id, f.value AS call_code
    FROM silver.v_page_document d
    JOIN silver.v_call_page_url u ON u.url = d.url
    JOIN silver.v_page_fact f ON f.url = d.url AND f.field = 'call_code' AND f.ordinal = 1
    WHERE d.site = 'funduszeunijne' AND d.is_current AND d.file_type IS NULL
      AND d.section IN ('regulation', 'criteria', 'application_form', 'agreement')
      AND d.doc_url ~ '^https://(www\.)?gov\.pl/web/[a-z0-9-]+/[A-Za-z0-9_-]+/?$'
), owners AS (
    -- Include direct listings too: an institution's shared schedule is not one call's article.
    SELECT article_url, offer_id FROM links
    UNION
    SELECT url, offer_id FROM silver.call WHERE offer_id IS NOT NULL
), unambiguous AS (
    SELECT article_url FROM owners GROUP BY article_url HAVING count(*) = 1
)
SELECT l.page_url, l.article_url, l.offer_id, l.call_code, a.value AS article_code
FROM links l
JOIN unambiguous u ON u.article_url = l.article_url
LEFT JOIN silver.v_page_fact a ON a.url = l.article_url AND a.site = 'govpl'
    AND a.field = 'call_code' AND a.ordinal = 1
WHERE NOT EXISTS (
    SELECT 1 FROM silver.call c
    WHERE c.offer_id = l.offer_id AND c.call_code <> l.call_code
);

-- Only the page downloader sees extra URLs. Document targets, missing documents,
-- gold and extraction below still join through the original page.
CREATE VIEW silver.v_call_page_fetch_target AS
SELECT url FROM silver.v_call_page_target
UNION
SELECT i.article_url FROM silver.v_intermediate_page i
JOIN silver.v_call_page_target t ON t.url = i.page_url;

-- Keep the direct files of 024. For a missing role, use a single verified article.
-- A missing/mismatched code or multiple articles for the role cannot supply files.
CREATE OR REPLACE VIEW silver.v_page_document_choice AS
WITH files AS (
    SELECT url, ordinal, doc_url, title, file_type,
           silver.document_role(section, title, file_type) AS role
    FROM silver.v_page_document
    WHERE is_current
), candidates AS (
    SELECT f.url, f.role, f.ordinal, f.doc_url, f.title, f.file_type, f.url AS origin
    FROM files f WHERE f.role IS NOT NULL
    UNION ALL
    SELECT i.page_url, f.role, f.ordinal, f.doc_url, f.title, f.file_type, i.article_url
    FROM silver.v_intermediate_page i
    JOIN files f ON f.url = i.article_url
    WHERE i.article_code = i.call_code AND f.role IS NOT NULL
), preferred AS (
    SELECT url, role, coalesce(max(CASE WHEN origin = url THEN origin END),
                               CASE WHEN min(origin) = max(origin) THEN min(origin) END) AS origin
    FROM candidates
    GROUP BY url, role
), ranked AS (
    SELECT c.*, row_number() OVER (
        PARTITION BY c.url, c.role
        ORDER BY c.role = 'regulation' AND c.title !~* 'regulamin', c.ordinal
    ) AS n
    FROM candidates c JOIN preferred p USING (url, role, origin)
)
SELECT url, role, ordinal, doc_url, title, file_type
FROM ranked
WHERE (role = 'regulation' AND n = 1) OR (role = 'criteria' AND n <= 2);
