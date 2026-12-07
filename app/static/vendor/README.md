# Vue vendor

默认 `index.html` 从 jsDelivr CDN 加载 Vue 3（含编译器）。

离线部署时，在本目录执行：

```bat
curl -L -o vue.global.js https://cdn.jsdelivr.net/npm/vue@3.5.13/dist/vue.global.js
```

并把 `index.html` 里的 CDN 脚本改成：

```html
<script src="/vendor/vue.global.js"></script>
```
