-- DataPilot 样例电商业务库建表脚本
-- 挂载到 docker-entrypoint-initdb.d/ 后，容器首次启动（数据卷为空）时自动执行，
-- 文件名字母顺序先于 seed.sql，因此建表先于灌入样例数据。

CREATE EXTENSION IF NOT EXISTS vector;

-- ===== 维度表 =====

CREATE TABLE IF NOT EXISTS regions (
    id   SERIAL PRIMARY KEY,
    name VARCHAR(64) NOT NULL UNIQUE
);
COMMENT ON TABLE regions IS '地区（大区）维度表';
COMMENT ON COLUMN regions.name IS '地区名称：华东、华南、华北、华西';

CREATE TABLE IF NOT EXISTS channels (
    id   SERIAL PRIMARY KEY,
    name VARCHAR(32) NOT NULL UNIQUE
);
COMMENT ON TABLE channels IS '销售渠道维度表';
COMMENT ON COLUMN channels.name IS '渠道名称：APP、小程序、PC官网、直播';

CREATE TABLE IF NOT EXISTS users (
    id            SERIAL PRIMARY KEY,
    name          VARCHAR(64) NOT NULL,
    region_id     INTEGER NOT NULL REFERENCES regions(id),
    member_level  VARCHAR(16) NOT NULL DEFAULT '普通',
    register_date DATE NOT NULL
);
COMMENT ON TABLE users IS '用户表';
COMMENT ON COLUMN users.region_id IS '用户所属地区 ID';
COMMENT ON COLUMN users.member_level IS '会员等级：普通、银卡、金卡';
COMMENT ON COLUMN users.register_date IS '注册日期';

CREATE TABLE IF NOT EXISTS products (
    id       SERIAL PRIMARY KEY,
    name     VARCHAR(128) NOT NULL,
    category VARCHAR(64)  NOT NULL,
    price    NUMERIC(12, 2) NOT NULL CHECK (price >= 0)
);
COMMENT ON TABLE products IS '商品表';
COMMENT ON COLUMN products.category IS '商品类目：数码、家居、服饰、食品';
COMMENT ON COLUMN products.price IS '商品标准单价（元）';

CREATE TABLE IF NOT EXISTS promotions (
    id            SERIAL PRIMARY KEY,
    name          VARCHAR(64) NOT NULL,
    promo_type    VARCHAR(16) NOT NULL,
    discount_rate NUMERIC(4, 2) NOT NULL CHECK (discount_rate > 0 AND discount_rate <= 1),
    region_id     INTEGER REFERENCES regions(id),
    start_date    DATE NOT NULL,
    end_date      DATE NOT NULL CHECK (end_date >= start_date)
);
COMMENT ON TABLE promotions IS '促销活动表，region_id 为空表示全国活动';
COMMENT ON COLUMN promotions.promo_type IS '活动类型：满减、折扣、秒杀';
COMMENT ON COLUMN promotions.discount_rate IS '折扣力度，0.85 表示 85 折';

-- ===== 事实表 =====

CREATE TABLE IF NOT EXISTS orders (
    id           SERIAL PRIMARY KEY,
    user_id      INTEGER NOT NULL REFERENCES users(id),
    region_id    INTEGER NOT NULL REFERENCES regions(id),
    channel_id   INTEGER NOT NULL REFERENCES channels(id),
    promotion_id INTEGER REFERENCES promotions(id),
    order_date   DATE NOT NULL,
    total_amount NUMERIC(12, 2) NOT NULL CHECK (total_amount >= 0),
    status       VARCHAR(16) NOT NULL DEFAULT 'completed'
        CHECK (status IN ('completed', 'cancelled', 'refunded'))
);
COMMENT ON TABLE orders IS '订单表，GMV、订单量、客单价的主要来源';
COMMENT ON COLUMN orders.region_id IS '订单所属地区 ID（下单时用户所在地区）';
COMMENT ON COLUMN orders.channel_id IS '下单渠道 ID';
COMMENT ON COLUMN orders.promotion_id IS '参与的促销活动 ID，未参与为空';
COMMENT ON COLUMN orders.total_amount IS '订单金额（元），等于明细 quantity * unit_price 之和';
COMMENT ON COLUMN orders.status IS 'completed 已完成，cancelled 已取消，refunded 已退款';

CREATE TABLE IF NOT EXISTS order_items (
    id         SERIAL PRIMARY KEY,
    order_id   INTEGER NOT NULL REFERENCES orders(id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    quantity   INTEGER NOT NULL CHECK (quantity > 0),
    unit_price NUMERIC(12, 2) NOT NULL CHECK (unit_price >= 0)
);
COMMENT ON TABLE order_items IS '订单明细表';
COMMENT ON COLUMN order_items.unit_price IS '成交单价（元），参与促销时低于标准单价';

CREATE TABLE IF NOT EXISTS refunds (
    id            SERIAL PRIMARY KEY,
    order_id      INTEGER NOT NULL UNIQUE REFERENCES orders(id),
    refund_date   DATE NOT NULL,
    refund_amount NUMERIC(12, 2) NOT NULL CHECK (refund_amount >= 0),
    reason        VARCHAR(32) NOT NULL
);
COMMENT ON TABLE refunds IS '退款表';
COMMENT ON COLUMN refunds.reason IS '退款原因：质量问题、不想要了、发货慢、描述不符';

CREATE TABLE IF NOT EXISTS inventory (
    id            SERIAL PRIMARY KEY,
    product_id    INTEGER NOT NULL REFERENCES products(id),
    region_id     INTEGER NOT NULL REFERENCES regions(id),
    snapshot_date DATE NOT NULL,
    stock_qty     INTEGER NOT NULL CHECK (stock_qty >= 0),
    UNIQUE (product_id, region_id, snapshot_date)
);
COMMENT ON TABLE inventory IS '库存日快照表，stock_qty = 0 表示缺货';

CREATE TABLE IF NOT EXISTS daily_traffic (
    id         SERIAL PRIMARY KEY,
    stat_date  DATE NOT NULL,
    region_id  INTEGER NOT NULL REFERENCES regions(id),
    channel_id INTEGER NOT NULL REFERENCES channels(id),
    visitors   INTEGER NOT NULL CHECK (visitors >= 0),
    page_views INTEGER NOT NULL CHECK (page_views >= 0),
    UNIQUE (stat_date, region_id, channel_id)
);
COMMENT ON TABLE daily_traffic IS '每日流量表：访客数 UV、浏览量 PV';

CREATE INDEX IF NOT EXISTS idx_users_region_id ON users(region_id);
CREATE INDEX IF NOT EXISTS idx_orders_region_date ON orders(region_id, order_date);
CREATE INDEX IF NOT EXISTS idx_orders_order_date ON orders(order_date);
CREATE INDEX IF NOT EXISTS idx_orders_channel_id ON orders(channel_id);
CREATE INDEX IF NOT EXISTS idx_orders_user_id ON orders(user_id);
CREATE INDEX IF NOT EXISTS idx_order_items_order_id ON order_items(order_id);
CREATE INDEX IF NOT EXISTS idx_order_items_product_id ON order_items(product_id);
CREATE INDEX IF NOT EXISTS idx_inventory_region_date ON inventory(region_id, snapshot_date);
CREATE INDEX IF NOT EXISTS idx_traffic_region_date ON daily_traffic(region_id, stat_date);

-- ===== 平台元数据（不属于业务库，SQL 白名单不包含这些表）=====

CREATE SCHEMA IF NOT EXISTS meta;

CREATE TABLE IF NOT EXISTS meta.schema_embeddings (
    doc_id       VARCHAR(128) PRIMARY KEY,
    doc_type     VARCHAR(16)  NOT NULL,
    content      TEXT         NOT NULL,
    content_hash CHAR(64)     NOT NULL,
    model        VARCHAR(64)  NOT NULL,
    embedding    vector(1024) NOT NULL
);
COMMENT ON TABLE meta.schema_embeddings IS 'Schema 召回用的表/指标向量索引，doc_type 为 table 或 metric';
