import { isSafeMint } from "../src/token-detector";

describe("Token Detector", () => {
  test("rejects token with unknown mint authority", () => {
    const metadata: any = {
      mint: "TokenXYZ",
      mint_authority: "unknown-authority",
      freeze_authority: "burnt",
      extensions: [],
    };
    expect(isSafeMint(metadata)).toBe(false);
  });

  test("rejects token with missing mint authority", () => {
    const metadata: any = {
      mint: "TokenXYZ",
      mint_authority: undefined,
      freeze_authority: "burnt",
      extensions: [],
    };
    expect(isSafeMint(metadata)).toBe(false);
  });

  test("rejects token with active freeze authority", () => {
    const metadata: any = {
      mint: "TokenXYZ",
      mint_authority: "TokenkegQfeZyiNwAJsyFbPVwwQnmZmB7mqUm2CFQ",
      freeze_authority: "FreezeAuth123",
      extensions: [],
    };
    expect(isSafeMint(metadata)).toBe(false);
  });

  test("accepts safe token", () => {
    const metadata: any = {
      mint: "TokenXYZ",
      mint_authority: "TokenkegQfeZyiNwAJsyFbPVwwQnmZmB7mqUm2CFQ",
      freeze_authority: "burnt-authority",
      extensions: [],
    };
    expect(isSafeMint(metadata)).toBe(true);
  });
});
