import ChatWindow from "@/components/ChatWindow";

export default function HomePage() {
  return (
    <main className="main">
      <h1 className="main__title">DataPilot</h1>
      <p className="main__subtitle">企业级数据分析 Agent 平台（ChatBI + 归因分析）</p>
      <ChatWindow />
    </main>
  );
}
