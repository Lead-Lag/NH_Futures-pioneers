import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

// 브라우저의 동일 출처 /api 요청만 로컬 실험 서버로 전달합니다.
// 실제 증권사 주소나 인증키를 개발 서버에 넣지 않습니다.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, ".", "VITE_");
  return {
    plugins: [react()],
    server: {
      port: 5173,
      strictPort: true,
      proxy: {
        "/api": {
          target: env.VITE_API_PROXY_TARGET || "http://127.0.0.1:8800",
          changeOrigin: true,
        },
      },
    },
  };
});
