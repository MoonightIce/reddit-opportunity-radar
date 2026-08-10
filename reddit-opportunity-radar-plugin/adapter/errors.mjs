export class AdapterError extends Error {
  constructor(code, message) {
    super(message);
    this.name = "AdapterError";
    this.code = code;
  }
}

export function isAdapterError(error) {
  return error instanceof AdapterError || Boolean(error && typeof error.code === "string");
}
