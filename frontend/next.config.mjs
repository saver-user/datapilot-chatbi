/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  // 生成最小化 standalone 产物，供多阶段 Docker 镜像直接使用。
  output: "standalone",
};

export default nextConfig;
