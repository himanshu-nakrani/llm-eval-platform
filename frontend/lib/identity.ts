import { z } from "zod";

export const workbenchIdentitySchema = z
  .object({
    tenant_id: z.string().min(1),
    roles: z.array(z.string().min(1)),
    reviewer_id: z.string().min(1),
  })
  .strict();

export type WorkbenchIdentity = z.infer<typeof workbenchIdentitySchema>;
