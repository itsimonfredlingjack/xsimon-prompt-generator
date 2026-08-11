import { request as httpRequest } from "node:http";

const PROXY = "http://127.0.0.1:54322/functions/v1/chat";

function probe(url) {
  return new Promise((resolve) => {
    const req = httpRequest(
      url,
      {
        method: "POST",
        timeout: 3000,
        headers: { "Content-Type": "application/json" },
      },
      (res) => {
        res.resume();
        resolve(res.statusCode === 401 || res.statusCode === 200);
      },
    );
    req.write("{}");
    req.end();
    req.on("error", () => resolve(false));
    req.on("timeout", () => {
      req.destroy();
      resolve(false);
    });
  });
}

const ok = await probe(PROXY);
if (ok) {
  console.log("Local functions: running at http://127.0.0.1:54322/functions/v1");
  process.exit(0);
}
console.log("Local functions: not running. Start with: npm run functions:serve");
process.exit(1);