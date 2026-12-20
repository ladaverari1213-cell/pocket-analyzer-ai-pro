-- Add atomic quota control for SIGNAL X. Run this after the profiles table was created.
create or replace function public.consume_free_prediction(p_user_id uuid)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_full_access boolean;
begin
    update public.profiles
       set free_predictions_used = free_predictions_used + 1,
           updated_at = now()
     where id = p_user_id
       and full_access = false
       and free_predictions_used < 5;

    if found then
        return true;
    end if;

    select full_access into v_full_access
      from public.profiles
     where id = p_user_id;

    return coalesce(v_full_access, false);
end;
$$;

revoke all on function public.consume_free_prediction(uuid) from public, anon, authenticated;
grant execute on function public.consume_free_prediction(uuid) to service_role;
