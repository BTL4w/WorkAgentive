# Chọn thư viện nguồn mở cho Generative UI của WorkAgentive

02/01/2027 · `main` tại `7371137` · [Kế hoạch triển khai](../superpowers/plans/2027-01-02-generic-generative-ui.md)

**Đề xuất thử [json-render](https://github.com/vercel-labs/json-render) ở frontend.** Đầu tiên dùng cùng dữ liệu T57.11 để so với registry React hiện có. Chỉ giữ thư viện khi chứng minh được có thể dùng chung cho mô phỏng tải và danh sách công việc với chi phí chấp nhận được. Chưa cần thay luồng chat, thêm agent hoặc thêm lượt gọi model.

## Quyết định cần đưa ra

[T57.11](../workload-layout.md) đã cho phép agent chọn thứ tự sáu khối, cột giờ và cách nhóm. [WorkloadBlocks](../../frontend/src/features/assistant/blocks/workload-blocks.tsx) hiện xử lý cả sắp xếp, tính chỉ số, chọn component và vẽ bảng. Khi thêm bảng công việc, phần đáng dùng chung là cách khai báo component, kiểm tra props, sắp xếp khối và kết xuất. Quyền xem từng việc, cách tính giờ và thứ hạng phương án có chủ sở hữu riêng.

Tiêu chí ưu tiên là chạy với [stack hiện có](../../frontend/package.json), dùng lại React và dữ liệu đã xác minh, giữ hợp đồng JSON ngắn của Python, mở lại hội thoại được, có đường lui và đo được chi phí. Các phiên bản dưới đây là bản khảo sát tại thời điểm thử.

| Ứng viên | Phần dùng lại được | Đánh đổi với WorkAgentive |
|---|---|---|
| **[json-render](https://github.com/vercel-labs/json-render)** · `@json-render/core` + `@json-render/react` 0.24.0 · Apache-2.0 | [Catalog bằng Zod](https://json-render.dev/docs/catalog), [registry ánh xạ sang React](https://json-render.dev/docs/registry), renderer đọc JSON. Dùng lại component, CSS, bản dịch và dữ liệu của ứng dụng. | Lựa chọn thử đầu tiên. Cần adapter ngắn tạo `root/elements` và giới hạn tính năng của spec. Lợi ích nhỏ nếu chỉ có một danh sách khối cố định. |
| **[OpenUI](https://github.com/thesysdev/openui)** · `@openuidev/react-lang` 1.4.3 · MIT | [Đăng ký component và render OpenUI Lang khi đang stream](https://github.com/thesysdev/openui/blob/main/packages/react-lang/README.md). [React UI](https://github.com/thesysdev/openui/blob/main/packages/react-ui/README.md) có sẵn bộ thành phần và giao diện chat. | Đáng cân nhắc khi cần hiện dần dashboard trong lúc model sinh nội dung. Với T57.11 sẽ phải chuyển JSON sang cú pháp khác hoặc thay đầu ra model, rồi kiểm tra thêm đường phát lại. |
| **[A2UI](https://github.com/a2ui-project/a2ui)** · `@a2ui/react` 0.17.3 · Apache-2.0 | Chuẩn trao đổi bố cục và dữ liệu cho nhiều client. [Ví dụ chính thức](https://a2ui.org/quickstart/) có server Python và client React, Flutter. | Xem lại khi có client thứ hai cần cùng giao thức. [Manifest React](https://github.com/a2ui-project/a2ui/blob/main/renderers/react/package.json) yêu cầu Zod 3. Bản đã thử gặp lỗi peer dependency trong cấu hình nghiêm ngặt. |

## Thử nghiệm cục bộ

Tạo ba dự án tạm tách biệt với Node 24.18.1, pnpm 10.34.5, React và React DOM 19.2.8, Zod 4.4.3. Dùng `pnpm install --ignore-scripts --strict-peer-dependencies`. Cùng một component bảng HTML nhận dòng giả có tên Lan, sau điều chỉnh 36 giờ, sức chứa 40 giờ. Renderer chỉ nhận hai khóa cột `spare`, `after`. Dữ liệu và phép trừ thuộc về component.

| Đầu vào thử | Cài đặt | Kết quả React renderToStaticMarkup | JS gzip của ví dụ |
|---|---|---|---:|
| React trực tiếp | Qua | Lan · 4 · 36 | 289 byte |
| json-render | Qua | Lan · 4 · 36 | 22.942 byte |
| OpenUI Lang | Qua | Lan · 4 · 36 | 36.549 byte |
| A2UI React | `ERR_PNPM_PEER_DEP_ISSUES`, cần `zod@^3.25.76` | Chưa thử render | — |

Đo từng entry bằng esbuild 0.27.3, ESM minify cho trình duyệt, đưa React, React DOM và Zod ra ngoài bundle, gzip mức 9. Entry json-render có gọi `catalog.validate` và xuất catalog để thử dữ liệu sai. TanStack Table chỉ được kiểm tra cài đặt. Cả hai renderer dùng bảng tự viết giống nhau. Phép đo **chưa cho biết** kích thước chunk Next.js, tốc độ tương tác, chất lượng model, số token hay chi phí của bộ UI đầy đủ. Lỗi A2UI chỉ kết luận được về cấu hình cài đặt đã thử.

**Giới hạn của catalog quan trọng hơn chênh lệch dung lượng.** Với `actions: {}` và props dùng `z.strictObject`, `catalog.validate` từ chối component lạ, cột `salary` và prop `url` ngoài schema. Tuy nhiên `visible: false` và `on.press.action = "setState"` đều hợp lệ ở cấp element. Thí nghiệm chỉ kiểm tra kết quả validate, chưa kích hoạt sự kiện. Vì vậy ứng dụng phải tự tạo cây từ danh sách lựa chọn cho phép. Cảnh báo, nút duyệt và dữ liệu riêng tư luôn do ứng dụng quản lý.

## Dùng lại thêm gì

| Nhu cầu | Quyết định |
|---|---|
| Bảng, thẻ, khoảng cách | [@json-render/shadcn](https://json-render.dev/docs/api/shadcn) có sẵn Table, Card, Stack. Kiểm tra khai báo kiểu Table 0.24.0 cho thấy `rows` là `string[][]`. Bảng hiện tại cần tiêu đề hàng, đơn vị, màu quá tải, bản dịch và dữ liệu có kiểu. Ưu tiên bọc bảng sẵn có. Có thể thử riêng Stack hoặc Card khi cần. |
| Bảng có sắp xếp, phân trang và biểu đồ | [TanStack Table](https://github.com/TanStack/table) và [Recharts](https://github.com/recharts/recharts) đều MIT. Chỉ thêm khi cần tính năng cụ thể như nhiều cột sắp xếp hoặc biểu đồ nhiều chuỗi. Dùng lại thanh tải CSS và bảng HTML cho đợt đầu. |
| Chat và sự kiện | [assistant-ui](https://github.com/assistant-ui/assistant-ui), [CopilotKit](https://github.com/CopilotKit/CopilotKit) và [AG-UI](https://github.com/ag-ui-protocol/ag-ui) hữu ích khi làm lại giao diện chat hoặc chuẩn hóa giao tiếp agent với client. Giữ transcript, sự kiện và snapshot đang hoạt động. |
| SDK tích hợp cả agent và UI | [Tambo](https://github.com/tambo-ai/tambo) đã lưu trữ repo và dừng dịch vụ Cloud. Tự vận hành vẫn khả thi nhưng cần gánh thêm bảo trì. Loại khỏi danh sách triển khai mới. |

Nếu thử nghiệm với hai nguồn dữ liệu chỉ thay `blocks.map` bằng một adapter dài hơn mà không giảm công việc khi thêm loại bảng mới, giữ registry hiện tại. Hợp đồng bố cục, kiểm tra quyền và dữ liệu có kiểu trong kế hoạch vẫn dùng được với cả hai phương án.

<details>
<summary>Chạy lại phép thử độc lập bằng Bash</summary>

Dùng một thư mục trống, có Node 24, pnpm hỗ trợ trường `packageManager`, npm và gzip. Cần kết nối registry. Script tạo ba thư mục con, không gọi model hay đọc dữ liệu ứng dụng. Đối chiếu lỗi A2UI trong log. Các phụ thuộc gián tiếp có thể thay đổi khi cài lại.

```bash
set -eu
mkdir jrender openui a2ui
install_probe() {
  node --input-type=module - "$@" > package.json <<'JS'
const dependencies = {react:"19.2.8","react-dom":"19.2.8",zod:"4.4.3"}
for (const arg of process.argv.slice(2)) {
  const i = arg.lastIndexOf("@")
  dependencies[arg.slice(0,i)] = arg.slice(i+1)
}
console.log(JSON.stringify({name:"genui-probe",private:true,type:"module",packageManager:"pnpm@10.34.5",dependencies}))
JS
  pnpm install --ignore-scripts --strict-peer-dependencies
}
(cd jrender && install_probe @json-render/core@0.24.0 @json-render/react@0.24.0 @tanstack/react-table@9.3.8)
(cd openui && install_probe @openuidev/react-lang@1.4.3)
(cd a2ui && install_probe @a2ui/react@0.17.3) || echo 'Inspect A2UI peer dependencies'
cat > common.mjs <<'JS'
import {createElement as h} from "react"
import {z} from "zod/v4"
const rows = [{member:"Lan", after:36, capacity:40}]
const props = z.strictObject({columns:z.array(z.enum(["spare","after"]))})
const Table = ({props}) => h("table",null,h("tbody",null,rows.map(r =>
  h("tr",{key:r.member},h("th",null,r.member),props.columns.map(c =>
    h("td",{key:c},c==="spare"?r.capacity-r.after:r.after))))))
JS
cp common.mjs jrender/base.mjs
echo 'export function App() {return h(Table,{props:props.parse({columns:["spare","after"]})})}' >> jrender/base.mjs
cp common.mjs jrender/json.mjs
cat >> jrender/json.mjs <<'JS'
import {defineCatalog} from "@json-render/core"
import {schema} from "@json-render/react/schema"
import {defineRegistry, JSONUIProvider, Renderer} from "@json-render/react"
const catalog = defineCatalog(schema,{components:{Table:{props,description:"Hours"}},actions:{}})
const {registry} = defineRegistry(catalog,{components:{Table}})
const spec = {root:"t",elements:{t:{type:"Table",props:{columns:["spare","after"]},children:[]}}}
export function App() {if(!catalog.validate(spec).success) return null
  return h(JSONUIProvider,{registry},h(Renderer,{registry,spec}))}
export {spec,catalog}
JS
cp common.mjs openui/lang.mjs
cat >> openui/lang.mjs <<'JS'
import {createLibrary,defineComponent,Renderer} from "@openuidev/react-lang"
const library = createLibrary({components:[defineComponent({name:"Table",description:"Hours",props,component:Table})],root:"Table"})
export function App() {return h(Renderer,{library,response:'root = Table(["spare","after"])',isStreaming:false})}
JS
for f in jrender/base jrender/json openui/lang
do
  echo "import {App} from './${f#*/}.mjs'" > "$f-test.mjs"
  cat >> "$f-test.mjs" <<'JS'
import {createElement as h} from "react"
import {renderToStaticMarkup} from "react-dom/server"
const html = renderToStaticMarkup(h(App))
console.log(html)
if (!html.includes("<th>Lan</th><td>4</td><td>36</td>")) throw Error("Wrong table")
JS
  node "$f-test.mjs"
  npm exec --yes --package=esbuild@0.27.3 -- esbuild "$f.mjs" --bundle --format=esm --platform=browser --minify --external:react --external:react-dom --external:zod --legal-comments=none --outfile="$f.js"
  gzip -n -9 -c "$f.js" | wc -c
done
node --input-type=module <<'JS'
import {catalog,spec} from "./jrender/json.mjs"
for (const extra of [{},{visible:false},{on:{press:{action:"setState",params:{statePath:"/x",value:true}}}},{props:{columns:["salary"]}},{type:"Other"},{props:{columns:["after"],url:"https://example.org"}}]) {
  console.log(JSON.stringify(extra),catalog.validate({...spec,elements:{t:{...spec.elements.t,...extra}}}).success)
}
JS
```

</details>
