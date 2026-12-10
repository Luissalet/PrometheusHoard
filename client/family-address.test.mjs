import assert from "node:assert/strict";
import test from "node:test";
import { familyAddress, fileAddress, filePath } from "./src/family-address.js";

test("family addresses encode each component and distinguish home from root", () => {
  assert.equal(familyAddress("job", "job + test"), "hoard://prometheus/job/job%20%2B%20test");
  assert.equal(fileAddress("folder", "demo", "/home/demo", "/home/demo"), "hoard://prometheus/folder/demo/home");
  assert.equal(fileAddress("file", "demo", "/home/demo/lab/notes #1.txt", "/home/demo"), "hoard://prometheus/file/demo/home/lab/notes%20%231.txt");
  assert.equal(fileAddress("file", "demo", "/home/demo2/lab/file", "/home/demo"), "hoard://prometheus/file/demo/root/home/demo2/lab/file");
  assert.equal(filePath("home"), "~");
  assert.equal(filePath("home/lab/notes #1.txt"), "~/lab/notes #1.txt");
  assert.equal(filePath("root"), "/");
  assert.equal(filePath("root/lab/file"), "/lab/file");
  for (const invalid of ["", "other/lab", "home/..", "root//lab", "home/."]) assert.equal(filePath(invalid), null);
});
