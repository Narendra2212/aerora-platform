function introspect_sample_times(model_name)
% INTROSPECT_SAMPLE_TIMES  Discover the actual return shape of
% Simulink.BlockDiagram.getSampleTimes for the installed MATLAB release,
% independent of the Python bridge -- run this directly in MATLAB first
% if you want to confirm field names by hand before trusting
% get_compiled_sample_times() in matlab_tools.py.
%
% Usage:
%   load_system('motor_test_1_')
%   introspect_sample_times('motor_test_1_')
%
% This does NOT modify the model. It compiles, inspects, and terminates.

    if nargin < 1
        error('introspect_sample_times:missingArg', 'Pass the model name, e.g. introspect_sample_times(''motor_test_1_'')');
    end

    st = Simulink.BlockDiagram.getSampleTimes(model_name);

    fprintf('class(st):      %s\n', class(st));
    fprintf('size(st):       %s\n', mat2str(size(st)));

    try
        props = properties(st);
        fprintf('properties(st): %s\n', strjoin(props, ', '));
    catch
        try
            fields = fieldnames(st);
            fprintf('fieldnames(st): %s\n', strjoin(fields, ', '));
        catch ME
            fprintf('Neither properties() nor fieldnames() worked: %s\n', ME.message);
        end
    end

    % Try to print the first element's content so its actual shape is visible,
    % not just its class name.
    try
        first = st(1);
        disp('First element of st:');
        disp(first);
    catch ME
        fprintf('Could not display st(1): %s\n', ME.message);
    end

    fprintf(['\nIf get_compiled_sample_times() in matlab_tools.py raises a\n' ...
             'MatlabCompileError, compare its introspection output against what\n' ...
             'this script just printed -- they should match, since both call the\n' ...
             'exact same MATLAB introspection. If the properties/fieldnames listed\n' ...
             'above do not include ''Value''/''SourceBlock'' or the other variants\n' ...
             'already tried in matlab_tools.py, add the correct names there.\n']);
end
