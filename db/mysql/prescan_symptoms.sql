-- 事前スキャンの症状（SC-05）。schema.sql の11テーブルを入れたあとに実行する。サーバー起動時にもなければ自動で作られる。
CREATE TABLE IF NOT EXISTS appraisal_symptoms (
    id INT NOT NULL AUTO_INCREMENT,
    case_id INT NOT NULL,
    symptom_code VARCHAR(32) NOT NULL,
    detail VARCHAR(200) NULL,
    recorded_at DATETIME(6) NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY (case_id) REFERENCES device_cases (id),
    UNIQUE (case_id, symptom_code),
    CHECK (symptom_code IN ('POWER','WATER','ACTIVATION_LOCK','DISPLAY','AUDIO','CAMERA','BUTTON','OTHER')),
    CHECK ((symptom_code = 'OTHER' AND detail IS NOT NULL) OR (symptom_code <> 'OTHER' AND detail IS NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
