-- DataPilot 样例电商业务库建表脚本
-- 挂载到 docker-entrypoint-initdb.d/ 后，容器首次启动时会自动执行本脚本
-- （文件名字母顺序先于 seed.sql，因此建表先于灌入样例数据）。

-- 地区表：GMV、销售额等指标常按地区下钻分析
CREATE TABLE IF NOT EXISTS regions (
    id   SERIAL PRIMARY KEY,
    name VARCHAR(64) NOT NULL UNIQUE
);

COMMENT ON TABLE regions IS '地区表，用于按区域维度分析销售数据';
COMMENT ON COLUMN regions.id IS '地区 ID';
COMMENT ON COLUMN regions.name IS '地区名称，例如 华东、华南、华北、华西';

-- 用户表
CREATE TABLE IF NOT EXISTS users (
    id        SERIAL PRIMARY KEY,
    name      VARCHAR(64) NOT NULL,
    region_id INTEGER NOT NULL REFERENCES regions(id)
);

COMMENT ON TABLE users IS '用户表，记录注册用户及其归属地区';
COMMENT ON COLUMN users.id IS '用户 ID';
COMMENT ON COLUMN users.name IS '用户姓名';
COMMENT ON COLUMN users.region_id IS '用户所属地区 ID，外键关联 regions.id';

-- 商品表
CREATE TABLE IF NOT EXISTS products (
    id       SERIAL PRIMARY KEY,
    name     VARCHAR(128) NOT NULL,
    category VARCHAR(64)  NOT NULL,
    price    NUMERIC(12, 2) NOT NULL CHECK (price >= 0)
);

COMMENT ON TABLE products IS '商品表';
COMMENT ON COLUMN products.id IS '商品 ID';
COMMENT ON COLUMN products.name IS '商品名称';
COMMENT ON COLUMN products.category IS '商品类目，例如 数码、家居、服饰、食品';
COMMENT ON COLUMN products.price IS '商品标准单价（元）';

-- 订单表：GMV / 销售额 / 订单总额相关问题主要查询此表
CREATE TABLE IF NOT EXISTS orders (
    id           SERIAL PRIMARY KEY,
    user_id      INTEGER NOT NULL REFERENCES users(id),
    region_id    INTEGER NOT NULL REFERENCES regions(id),
    order_date   DATE NOT NULL,
    total_amount NUMERIC(12, 2) NOT NULL CHECK (total_amount >= 0),
    status       VARCHAR(16) NOT NULL DEFAULT 'completed'
);

COMMENT ON TABLE orders IS '订单表，记录每笔订单的地区、下单日期与订单总额（GMV 口径的主要来源）';
COMMENT ON COLUMN orders.id IS '订单 ID';
COMMENT ON COLUMN orders.user_id IS '下单用户 ID，外键关联 users.id';
COMMENT ON COLUMN orders.region_id IS '订单所属地区 ID，外键关联 regions.id（为方便按地区聚合，订单上冗余保存地区，取用户下单时所属地区）';
COMMENT ON COLUMN orders.order_date IS '下单日期';
COMMENT ON COLUMN orders.total_amount IS '订单总金额（元），即该订单的 GMV / 销售额';
COMMENT ON COLUMN orders.status IS '订单状态，例如 completed（已完成）、cancelled（已取消）、refunded（已退款）';

-- 订单明细表
CREATE TABLE IF NOT EXISTS order_items (
    id         SERIAL PRIMARY KEY,
    order_id   INTEGER NOT NULL REFERENCES orders(id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    quantity   INTEGER NOT NULL CHECK (quantity > 0),
    unit_price NUMERIC(12, 2) NOT NULL CHECK (unit_price >= 0)
);

COMMENT ON TABLE order_items IS '订单明细表，记录每笔订单中包含的商品、数量与成交单价';
COMMENT ON COLUMN order_items.id IS '订单明细 ID';
COMMENT ON COLUMN order_items.order_id IS '所属订单 ID，外键关联 orders.id';
COMMENT ON COLUMN order_items.product_id IS '商品 ID，外键关联 products.id';
COMMENT ON COLUMN order_items.quantity IS '购买数量';
COMMENT ON COLUMN order_items.unit_price IS '该笔明细的成交单价（元），可能与商品标准单价不同（促销折扣等）';

-- 常用索引：按地区、按日期的聚合查询（GMV 环比/下钻）是高频访问路径
CREATE INDEX IF NOT EXISTS idx_users_region_id ON users(region_id);
CREATE INDEX IF NOT EXISTS idx_orders_region_id ON orders(region_id);
CREATE INDEX IF NOT EXISTS idx_orders_order_date ON orders(order_date);
CREATE INDEX IF NOT EXISTS idx_orders_user_id ON orders(user_id);
CREATE INDEX IF NOT EXISTS idx_order_items_order_id ON order_items(order_id);
CREATE INDEX IF NOT EXISTS idx_order_items_product_id ON order_items(product_id);
