export type CoreCall = (operation: string, data: string) => string;
export const create: () => CoreCall;
