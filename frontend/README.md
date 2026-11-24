# Vue 可视化

从仓库根目录运行 `npm --prefix frontend ci` 和 `npm --prefix frontend run dev`。Vite 将 `/api` 转发到本机 8000 端口，可用 `VITE_API_PROXY` 修改目标。构建命令为 `npm --prefix frontend run build`，生产部署的静态服务应将同源 `/api/` 请求反代至 FastAPI。
