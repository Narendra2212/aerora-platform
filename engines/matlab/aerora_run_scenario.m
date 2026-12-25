function out = aerora_run_scenario(model, scenarioJson)
%AERORA_RUN_SCENARIO Simulate one fault scenario without changing the model.
%   Uses Simulink.SimulationInput, so variables apply to this run only. Each
%   fault variable must already exist, with a default of 0, in the model
%   workspace or the base workspace.
%   Returns JSON with one result per check. The caller decides pass or fail.
s = jsondecode(scenarioJson);
in = Simulink.SimulationInput(model);
in = in.setModelParameter('StopTime', num2str(s.stop_time, 17), ...
    'SignalLogging', 'on', 'SignalLoggingName', 'logsout', 'ReturnWorkspaceOutputs', 'on');
result = struct('error', '', 'checks', []);
for k = 1:numel(s.variables)
    name = s.variables(k).name;
    % An unused variable would make the fault scenario pass without any fault.
    try
        used = Simulink.findVars(model, 'Name', name);
    catch err
        result.error = err.message;
        out = jsonencode(result);
        return
    end
    if isempty(used)
        result.error = sprintf('the model does not use the variable %s', name);
        out = jsonencode(result);
        return
    end
    % The model workspace hides a base workspace value of the same name, so
    % the value must go where the model really reads it.
    places = unique({used.SourceType});
    if isequal(places, {'model workspace'})
        in = in.setVariable(name, s.variables(k).value, 'Workspace', model);
    elseif isequal(places, {'base workspace'})
        in = in.setVariable(name, s.variables(k).value);
    else
        result.error = sprintf('%s must be in the model workspace or the base workspace, not in: %s', name, strjoin(places, ', '));
        out = jsonencode(result);
        return
    end
end
try
    simOut = sim(in);
catch err
    result.error = err.message;
    out = jsonencode(result);
    return
end
if ~isempty(simOut.ErrorMessage)
    result.error = simOut.ErrorMessage;
    out = jsonencode(result);
    return
end
checks = cell(1, numel(s.checks));
for k = 1:numel(s.checks)
    checks{k} = measure(simOut, s.checks(k));
end
result.checks = checks;
out = jsonencode(result);
end

function r = measure(simOut, c)
r = struct('signal', c.signal, 'error', '', 'samples', 0, 'nonfinite', 0, 'min', [], 'max', [], 'final', []);
try
    el = simOut.get('logsout').getElement(c.signal);
catch
    el = [];
end
if isempty(el) || ~isa(el, 'Simulink.SimulationData.Signal') || ~isa(el.Values, 'timeseries')
    r.error = 'the signal is not logged exactly once as a single time series';
    return
end
t = el.Values.Time(:);
d = double(squeeze(el.Values.Data));
if ~isvector(d) || numel(d) ~= numel(t)
    r.error = 'the signal is not a scalar';
    return
end
d = d(t >= c.after & t <= c.until);
d = d(:);
r.samples = numel(d);
r.nonfinite = sum(~isfinite(d));
d = d(isfinite(d));
if ~isempty(d)
    r.min = min(d);
    r.max = max(d);
    r.final = d(end);
end
end
